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
