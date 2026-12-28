"""Claude via the Anthropic Messages API (ADR-002: Sonnet for the agent, Haiku for extraction).

Needs `pip install anthropic` and ANTHROPIC_API_KEY. Model ids come from
environment variables so they can be changed without a code change. No sampling
parameters: the current models reject them. ``max_tokens`` also covers thinking.
"""

from __future__ import annotations

import os
from typing import Any

from app.agents.providers.base import ModelTurn, ProviderError, ToolCall
from app.core.provider_types import (
    DEFAULT_AGENT_MODEL,
    DEFAULT_EXTRACTION_MODEL,
    has_api_key,
    resolve_agent_model,
)


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str | None = None, max_tokens: int = 8000, client: Any = None, timeout_s: float = 60):
        self.model = resolve_agent_model(model)
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        if client is None:
            try:
                import anthropic  # noqa: PLC0415 -- optional dependency
            except ImportError as e:
                raise ProviderError("anthropic package not installed (pip install -e '.[agent]')") from e
            if not has_api_key("ANTHROPIC_API_KEY"):
                raise ProviderError("ANTHROPIC_API_KEY is not set")
            # Disable silent SDK retries so cumulative wall-time and cost budgets are controlled explicitly
            client = anthropic.Anthropic(timeout=timeout_s, max_retries=0)
        self.client = client

    def complete(
        self,
        system: str,
        messages: list[dict],
        tools: list[dict],
        *,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> ModelTurn:
        eff_max_tokens = self.max_tokens if max_tokens is None else max_tokens
        if eff_max_tokens <= 0:
            raise ProviderError("non_positive_max_tokens")
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": eff_max_tokens,
            "system": system,
            "messages": messages,
            "tools": tools,
        }
        if timeout_s is not None:
            kwargs["timeout"] = min(self.timeout_s, max(0.1, float(timeout_s)))
        try:
            r = self.client.messages.create(**kwargs)
        except Exception as e:  # noqa: BLE001
            raise ProviderError(type(e).__name__) from e
        turn = ModelTurn(tokens_in=getattr(r.usage, "input_tokens", 0), tokens_out=getattr(r.usage, "output_tokens", 0),
                         stop=getattr(r, "stop_reason", "end_turn") or "end_turn")
        turn.raw_blocks = list(r.content)  # thinking blocks must go back unchanged with the tool calls
        for b in r.content:
            if b.type == "text":
                turn.text += b.text
            elif b.type == "tool_use":
                turn.tool_calls.append(ToolCall(id=b.id, name=b.name, input=dict(b.input or {})))
        return turn


def available() -> bool:
    if not has_api_key("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401,PLC0415
    except ImportError:
        return False
    return True
