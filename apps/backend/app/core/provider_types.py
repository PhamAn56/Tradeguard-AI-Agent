"""Canonical ModelProvider protocol and turn types (REL-03C).

Shared across app/documents/extraction and app/agents/providers without coupling
document intelligence to agent runtime provider implementations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class ModelTurn:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    stop: str = "end_turn"  # end_turn | tool_use | max_tokens
    raw_blocks: list = field(default_factory=list)  # content as the provider returned it, when it must be replayed

    def assistant_blocks(self) -> list[dict]:
        if self.raw_blocks:
            return self.raw_blocks
        blocks: list[dict] = [{"type": "text", "text": self.text}] if self.text else []
        blocks += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in self.tool_calls]
        return blocks


class ModelProvider(Protocol):
    name: str
    model: str

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn: ...


class ProviderError(Exception):
    pass


DEFAULT_AGENT_MODEL = "claude-sonnet-5-5"
DEFAULT_EXTRACTION_MODEL = "claude-haiku-5-5"


def has_api_key(env_var: str = "ANTHROPIC_API_KEY") -> bool:
    """Return True only when the configured API key env var is non-empty and non-whitespace."""
    import os  # noqa: PLC0415

    return bool((os.environ.get(env_var) or "").strip())


def resolve_model_id(explicit: str | None, env_var: str, default_model: str) -> str:
    """Resolve a non-empty, validated model ID without falling back to empty strings or wrong roles.

    Handles unset env vars, empty strings (e.g. Docker Compose ``VAR=${VAR:-}``), and whitespace.
    Raises ProviderError if an explicit/env model ID contains whitespace or control characters.
    """
    import os  # noqa: PLC0415
    import re  # noqa: PLC0415

    raw = explicit if (explicit is not None and explicit.strip()) else os.environ.get(env_var)
    candidate = (raw or "").strip()
    if not candidate:
        return default_model
    if not re.fullmatch(r"[A-Za-z0-9._:/-]{2,128}", candidate):
        raise ProviderError(f"invalid_model_id:{env_var}")
    return candidate


def resolve_agent_model(explicit: str | None = None) -> str:
    """Resolve reasoning/agent model ID from explicit arg -> TG_AGENT_MODEL -> DEFAULT_AGENT_MODEL."""
    return resolve_model_id(explicit, "TG_AGENT_MODEL", DEFAULT_AGENT_MODEL)


def resolve_extraction_model(explicit: str | None = None) -> str:
    """Resolve document extraction model ID from explicit arg -> TG_EXTRACTION_MODEL -> DEFAULT_EXTRACTION_MODEL."""
    return resolve_model_id(explicit, "TG_EXTRACTION_MODEL", DEFAULT_EXTRACTION_MODEL)
