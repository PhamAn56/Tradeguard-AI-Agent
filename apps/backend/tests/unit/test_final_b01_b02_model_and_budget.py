"""FINAL-B01 & FINAL-B02 Regression Suite: Model Config Resolution & Hard Budget Enforcement."""

from __future__ import annotations

import time

import pytest

from app.agents.providers import anthropic_provider
from app.agents.providers.base import ModelTurn, ProviderError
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

    # Docker Compose passes VAR=${VAR:-} as empty string "" — must NEVER yield "" or swap roles
    monkeypatch.setenv("TG_AGENT_MODEL", "")
    monkeypatch.setenv("TG_EXTRACTION_MODEL", "   ")
    assert resolve_agent_model() == DEFAULT_AGENT_MODEL
    assert resolve_extraction_model() == DEFAULT_EXTRACTION_MODEL

    # Explicit TG_AGENT_MODEL must NEVER leak into extraction model when TG_EXTRACTION_MODEL is empty
    monkeypatch.setenv("TG_AGENT_MODEL", "claude-sonnet-custom")
    monkeypatch.setenv("TG_EXTRACTION_MODEL", "")
    assert resolve_agent_model() == "claude-sonnet-custom"
    assert resolve_extraction_model() == DEFAULT_EXTRACTION_MODEL

    # Explicit valid override wins and trims whitespace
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


# --------------------------------------------------------------------------- FINAL-B02
def test_b02_pre_call_oversized_prompt_blocks_before_calling_provider():
    called = {"n": 0}

    class SpyProvider:
        name = "spy"
        model = "spy-model"
        max_tokens = 4000

        def complete(self, system, messages, tools):
            called["n"] += 1
            return ModelTurn(text="should never run")

    budget = BudgetCounter(Limits(max_tokens_in=50, max_tokens_total=100, output_reserve_tokens=20))
    res = run_loop(
        SpyProvider(),
        system="x" * 400,  # ~100 estimated tokens > max_tokens_in=50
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


def test_b02_caps_provider_max_tokens_to_remaining_budget_and_enforces_cost_and_wall_time():
    seen_max_tokens: list[int] = []

    class CapProvider:
        name = "cap"
        model = "cap-model"
        max_tokens = 8000

        def complete(self, system, messages, tools):
            seen_max_tokens.append(self.max_tokens)
            return ModelTurn(text="thinking", tokens_in=500, tokens_out=400)

    prov = CapProvider()
    budget = BudgetCounter(
        Limits(max_steps=5, max_tokens_in=10_000, max_tokens_total=1200, output_reserve_tokens=100, max_cost_usd=0.005)
    )
    res = run_loop(
        prov,
        system="sys",
        brief="brief",
        tools=[],
        dispatch=lambda name, inp: ToolResult(True, {}),
        budget=budget,
        no_progress=NoProgressDetector(limit=10),
        trace=TraceWriter("t-cap"),
        skill_ids=["SKILL-008"],
        is_finished=lambda: False,
    )
    assert res.stop_reason == StopReason.BUDGET_EXHAUSTED
    # First call capped below 8000 to fit remaining total token budget
    assert seen_max_tokens and seen_max_tokens[0] < 8000
    # Original max_tokens restored after loop
    assert prov.max_tokens == 8000
    assert budget.cost_usd > 0

    # Wall-time timeout check
    expired_budget = BudgetCounter(Limits(max_seconds=0.01))
    expired_budget.started = time.monotonic() - 5.0
    assert expired_budget.pre_call_check(10) is not None
