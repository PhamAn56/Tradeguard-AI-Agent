"""Opt-in OpenAI-compatible live provider (Gemini preset). No network: a fake transport
answers like the real API, so the Harness path is exercised end to end."""

import json
from pathlib import Path

import pytest

from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.providers import openai_compat_provider as oc
from app.agents.providers.base import ProviderError
from app.agents.runtime.service import evaluate, live_provider
from app.repositories.store import RunStore

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


def reply(tool=None, args=None, text="", finish=None):
    msg = {"role": "assistant", "content": text or None}
    if tool:
        msg["tool_calls"] = [{"id": f"c-{tool}", "type": "function",
                              "function": {"name": tool, "arguments": json.dumps(args or {})}}]
    return {"choices": [{"message": msg, "finish_reason": finish or ("tool_calls" if tool else "stop")}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20}}


def test_message_and_tool_conversion():
    msgs = [{"role": "user", "content": "brief"},
            {"role": "assistant", "content": [{"type": "text", "text": "ok"},
                                              {"type": "tool_use", "id": "t1", "name": "read_ledger", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "{\"a\":1}"}]}]
    out = oc.to_openai_messages("sys", msgs)
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool"]
    assert out[2]["tool_calls"][0]["function"]["name"] == "read_ledger" and out[3]["tool_call_id"] == "t1"
    tools = oc.to_openai_tools([{"name": "finish", "description": "d", "input_schema": {"type": "object"}}])
    assert tools[0]["function"]["parameters"] == {"type": "object"}


def test_opt_in_only_and_key_never_required_for_default(monkeypatch):
    monkeypatch.delenv("TG_AGENT_PROVIDER", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert not oc.available() and isinstance(live_provider(), str)
    monkeypatch.setenv("TG_AGENT_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert "not set" in live_provider()
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    p = live_provider()
    assert p.name == "gemini" and p.model


def test_http_errors_become_provider_error_without_key_in_message():
    def boom(url, headers, body, t):
        raise ProviderError("HTTP 401 UNAUTHENTICATED")
    p = oc.OpenAICompatProvider("gemini", transport=boom)
    with pytest.raises(ProviderError) as e:
        p.complete("s", [{"role": "user", "content": "x"}], [])
    assert "test-key" not in str(e.value)


def test_malformed_arguments_are_not_guessed():
    p = oc.OpenAICompatProvider("gemini", transport=lambda *a: {
        "choices": [{"message": {"tool_calls": [{"id": "x", "function": {"name": "read_ledger",
                                                                          "arguments": "{bad"}}]}}]})
    t = p.complete("s", [{"role": "user", "content": "x"}], [])
    assert t.tool_calls[0].input == {"_unparsed_arguments": True}


def test_gemini_runs_case3_through_the_harness(monkeypatch):
    """Same loop, Harness and tool permissions as Claude; labelled live with the provider name."""
    store = RunStore()
    st = Engine(store=store, registry=default_registry(backoff_s=0)).run(
        json.loads((FIX / "case3_beneficiary_change.json").read_text()))
    script = iter([
        reply("select_skill", {"skill_id": "SKILL-007", "reason": "OBL-BEN open"}),
        reply("propose_fact", {"field_name": "unit_price", "value": "1", "source_ref": "email:e3-1",
                               "rationale": "x"}),  # tool of another skill: Harness must deny
        reply("read_master"),
        reply("finish", {"outcome": "needs_human", "summary": "callback needed", "evidence_refs": ["PAY-002"]}),
    ])
    seen_tools = []

    def transport(url, headers, body, t):
        assert url.endswith("/chat/completions") and headers["Authorization"] == "Bearer k"
        seen_tools.append({f["function"]["name"] for f in body.get("tools", [])})
        return next(script)

    monkeypatch.setenv("TG_AGENT_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(oc, "_http_post", transport)
    r = evaluate(st, store)
    assert r["provider_mode"] == "live" and r["actual_variant"] == "v2"
    assert r["gate_after"] == r["gate_before"] == "BLOCKED"
    assert "propose_fact" not in seen_tools[0] and "read_master" in seen_tools[1]
    denied = [e for e in r["trace"] if e["kind"] == "tool" and e["tool"] == "propose_fact"]
    assert denied and denied[0]["allowed"] is False and r["facts"] == []


def test_gemini_thought_signature_is_replayed_and_non_ascii_key_refused(monkeypatch):
    sig = {"google": {"thought_signature": "abc"}}
    first = {"choices": [{"message": {"tool_calls": [{"id": "c1", "extra_content": sig,
             "function": {"name": "read_ledger", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]}
    p = oc.OpenAICompatProvider("gemini", transport=lambda *a: first)
    turn = p.complete("s", [{"role": "user", "content": "x"}], [])
    msgs = [{"role": "user", "content": "x"}, {"role": "assistant", "content": turn.assistant_blocks()}]
    out = oc.to_openai_messages("s", msgs)
    assert out[2]["tool_calls"][0]["extra_content"] == sig
    monkeypatch.setenv("GEMINI_API_KEY", "khóa-sai")
    bad = oc.OpenAICompatProvider("gemini")
    with pytest.raises(ProviderError, match="non-ASCII"):
        bad.complete("s", [{"role": "user", "content": "x"}], [])


def test_rate_limit_is_retried_within_deadline_then_fails_safe():
    calls, slept, now = [], [], [0.0]

    def flaky(url, headers, body, t):
        calls.append(t)
        if len(calls) < 3:
            raise ProviderError("HTTP 429 RESOURCE_EXHAUSTED")
        return reply(text="ok")

    def sleep(s):
        slept.append(s)
        now[0] += s
    p = oc.OpenAICompatProvider("gemini", transport=flaky, sleep=sleep, clock=lambda: now[0])
    assert p.complete("s", [{"role": "user", "content": "x"}], [], timeout_s=200).text == "ok"
    assert slept == [10.0, 30.0] and p.retries == 2
    # deadline too short for a retry: fails as SYSTEM_FAILURE instead of waiting past the budget
    p2 = oc.OpenAICompatProvider("gemini", transport=lambda *a: (_ for _ in ()).throw(ProviderError("HTTP 503")),
                                 sleep=sleep, clock=lambda: now[0])
    with pytest.raises(ProviderError):
        p2.complete("s", [{"role": "user", "content": "x"}], [], timeout_s=5)
    # non-transient errors are never retried
    p3 = oc.OpenAICompatProvider("gemini", transport=lambda *a: (_ for _ in ()).throw(ProviderError("HTTP 400")),
                                 sleep=sleep, clock=lambda: now[0])
    with pytest.raises(ProviderError, match="400"):
        p3.complete("s", [{"role": "user", "content": "x"}], [], timeout_s=200)
    assert p3.retries == 0
