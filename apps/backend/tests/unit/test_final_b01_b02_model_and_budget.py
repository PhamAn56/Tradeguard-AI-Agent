"""FINAL-B01, FINAL-B02 & R27-01 Regression Suite: Model Config Resolution & Hard Budget Enforcement."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.agents.providers import anthropic_provider
from app.agents.providers.base import ModelTurn, ProviderError, ToolCall
from app.agents.runtime.agent_loop import run_loop
from app.core.provider_types import (
    DEFAULT_AGENT_MODEL,
    DEFAULT_EXTRACTION_MODEL,
    has_api_key,
    resolve_agent_model,
    resolve_extraction_model,
)
from app.documents.extraction.hybrid import default_extraction_provider
from app.harness.budget import BudgetCounter, Limits, NoProgressDetector
from app.harness.stop_reasons import StopReason
from app.harness.trace import TraceWriter
from app.tools.registry.registry import ToolResult


# --------------------------------------------------------------------------- FINAL-B01
def test_b01_model_config_handles_unset_empty_whitespace_and_explicit(monkeypatch):
    monkeypatch.delenv("TG_AGENT_MODEL", raising=False)
    monkeypatch.delenv("TG_EXTRACTION_MODEL", raising=False)
    assert resolve_agent_model() == DEFAULT_AGENT_MODEL
    assert resolve_extraction_model() == DEFAULT_EXTRACTION_MODEL

    monkeypatch.setenv("TG_AGENT_MODEL", "")
    monkeypatch.setenv("TG_EXTRACTION_MODEL", "   ")
    assert resolve_agent_model() == DEFAULT_AGENT_MODEL
    assert resolve_extraction_model() == DEFAULT_EXTRACTION_MODEL

    monkeypatch.setenv("TG_AGENT_MODEL", "claude-sonnet-custom")
    monkeypatch.setenv("TG_EXTRACTION_MODEL", "")
    assert resolve_agent_model() == "claude-sonnet-custom"
    assert resolve_extraction_model() == DEFAULT_EXTRACTION_MODEL

    assert resolve_agent_model("  claude-opus-test  ") == "claude-opus-test"
    assert resolve_extraction_model("claude-haiku-test") == "claude-haiku-test"


def test_b01_invalid_model_id_rejected_and_whitespace_api_key_not_available(monkeypatch):
    monkeypatch.setenv("TG_AGENT_MODEL", "bad model with spaces")
    with pytest.raises(ProviderError, match="invalid_model_id"):
        resolve_agent_model()

    monkeypatch.setenv("ANTHROPIC_API_KEY", "   ")
    assert has_api_key("ANTHROPIC_API_KEY") is False
    assert anthropic_provider.available() is False
    prov, status = default_extraction_provider()
    assert prov is None and status.startswith("unavailable:")


def test_b01_anthropic_provider_never_receives_empty_model(monkeypatch):
    monkeypatch.setenv("TG_AGENT_MODEL", "")
    p = anthropic_provider.AnthropicProvider(model="", client=object())
    assert p.model == DEFAULT_AGENT_MODEL


# --------------------------------------------------------------------------- FINAL-B02 & R27-01
def test_b02_pre_call_oversized_prompt_blocks_before_calling_provider():
    called = {"n": 0}

    class SpyProvider:
        name = "spy"
        model = "spy-model"
        max_tokens = 4000

        def complete(self, system, messages, tools, *, max_tokens=None, timeout_s=None):
            called["n"] += 1
            return ModelTurn(text="should never run")

    budget = BudgetCounter(Limits(max_tokens_in=50, max_tokens_total=100, output_reserve_tokens=20))
    res = run_loop(
        SpyProvider(),
        system="x" * 400,
        brief="investigate",
        tools=[],
        dispatch=lambda name, inp: ToolResult(True, {}),
        budget=budget,
        no_progress=NoProgressDetector(),
        trace=TraceWriter("t-oversized"),
        skill_ids=["SKILL-008"],
        is_finished=lambda: False,
    )
    assert res.stop_reason == StopReason.BUDGET_EXHAUSTED
    assert called["n"] == 0
    assert "pre-call" in res.detail


def test_r27_01_insufficient_monetary_budget_and_zero_remaining_output_budget():
    # Monetary reserve check blocks BEFORE calling provider
    called = {"n": 0}

    class MonetarySpy:
        name = "mspy"
        model = "mspy-model"
        max_tokens = 4000

        def complete(self, system, messages, tools, *, max_tokens=None, timeout_s=None):
            called["n"] += 1
            return ModelTurn(text="never")

    # output_reserve_tokens=512 at $15/MTok = $0.00768 > max_cost_usd=0.001
    budget = BudgetCounter(Limits(max_cost_usd=0.001, output_reserve_tokens=512))
    res = run_loop(
        MonetarySpy(),
        system="sys",
        brief="brief",
        tools=[],
        dispatch=lambda name, inp: ToolResult(True, {}),
        budget=budget,
        no_progress=NoProgressDetector(),
        trace=TraceWriter("t-money"),
        skill_ids=["SKILL-008"],
        is_finished=lambda: False,
    )
    assert res.stop_reason == StopReason.BUDGET_EXHAUSTED
    assert called["n"] == 0
    assert "estimated cost" in res.detail
    assert budget.as_dict()["cost_is_estimated"] is True

    # Zero remaining output budget must return 0 (NEVER force 1)
    zero_tok = BudgetCounter(Limits(max_tokens_total=100, max_cost_usd=10.0))
    zero_tok.tokens_in = 100
    assert zero_tok.remaining_output_budget(0) == 0
    assert zero_tok.capped_max_tokens(4000, 0) == 0

    zero_money = BudgetCounter(Limits(max_tokens_total=100_000, max_cost_usd=0.0001))
    zero_money.cost_usd = 0.0001
    assert zero_money.remaining_output_budget(0) == 0
    assert zero_money.capped_max_tokens(4000, 0) == 0


def test_r27_01_post_call_exhaustion_stops_before_dispatching_tool_calls():
    dispatched = {"n": 0}

    class HeavyTurnProvider:
        name = "heavy"
        model = "heavy-model"
        max_tokens = 4000

        def complete(self, system, messages, tools, *, max_tokens=None, timeout_s=None):
            return ModelTurn(
                text="calling tool",
                tool_calls=[ToolCall(id="tc1", name="read_ledger", input={})],
                tokens_in=500,
                tokens_out=600,  # total 1100 >= max_tokens_total=1000
            )

    def spy_dispatch(name, inp):
        dispatched["n"] += 1
        return ToolResult(True, {})

    budget = BudgetCounter(Limits(max_steps=5, max_tokens_in=5000, max_tokens_total=1000, output_reserve_tokens=100))
    res = run_loop(
        HeavyTurnProvider(),
        system="sys",
        brief="brief",
        tools=[],
        dispatch=spy_dispatch,
        budget=budget,
        no_progress=NoProgressDetector(),
        trace=TraceWriter("t-post-call"),
        skill_ids=["SKILL-008"],
        is_finished=lambda: False,
    )
    assert res.stop_reason == StopReason.BUDGET_EXHAUSTED
    assert dispatched["n"] == 0  # Tool MUST NOT be dispatched after post-call budget exhaustion


def test_r27_01_timeout_near_deadline_and_provider_failure():
    seen_timeouts: list[float] = []

    class TimeoutSpy:
        name = "tspy"
        model = "tspy-model"
        max_tokens = 2000

        def complete(self, system, messages, tools, *, max_tokens=None, timeout_s=None):
            seen_timeouts.append(timeout_s)
            raise ProviderError("APITimeoutError")

    budget = BudgetCounter(Limits(max_seconds=2.5))
    budget.started = time.monotonic() - 2.0  # ~0.5s remaining
    res = run_loop(
        TimeoutSpy(),
        system="sys",
        brief="brief",
        tools=[],
        dispatch=lambda name, inp: ToolResult(True, {}),
        budget=budget,
        no_progress=NoProgressDetector(),
        trace=TraceWriter("t-timeout"),
        skill_ids=["SKILL-008"],
        is_finished=lambda: False,
    )
    assert res.stop_reason == StopReason.SYSTEM_FAILURE
    assert seen_timeouts and 0.0 < seen_timeouts[0] <= 1.0


def test_r27_01_shared_provider_concurrent_calls_do_not_mutate_max_tokens():
    """Shared provider reused across threads receives per-call max_tokens without mutating self.max_tokens."""
    seen: list[tuple[int, int]] = []

    class SharedProvider:
        name = "shared"
        model = "shared-model"
        max_tokens = 8000

        def complete(self, system, messages, tools, *, max_tokens=None, timeout_s=None):
            time.sleep(0.01)
            seen.append((self.max_tokens, max_tokens))
            return ModelTurn(text="done", tokens_in=50, tokens_out=50)

    shared = SharedProvider()

    def run_one(limit_total: int):
        b = BudgetCounter(Limits(max_steps=1, max_tokens_total=limit_total, output_reserve_tokens=50))
        return run_loop(
            shared,
            system="sys",
            brief="brief",
            tools=[],
            dispatch=lambda name, inp: ToolResult(True, {}),
            budget=b,
            no_progress=NoProgressDetector(),
            trace=TraceWriter(f"t-{limit_total}"),
            skill_ids=["SKILL-008"],
            is_finished=lambda: True,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(run_one, 500)
        f2 = pool.submit(run_one, 1500)
        f1.result()
        f2.result()

    assert shared.max_tokens == 8000
    assert all(attr_val == 8000 for attr_val, _ in seen)
    passed_caps = sorted(cap for _, cap in seen)
    assert passed_caps[0] < passed_caps[1] < 8000
