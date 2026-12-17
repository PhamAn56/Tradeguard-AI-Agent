"""Model provider interface for the tool-use loop.

Messages use the Anthropic Messages shape (role + content blocks with
`tool_use` / `tool_result`), which every provider here understands.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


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

    def assistant_blocks(self) -> list[dict]:
        blocks: list[dict] = [{"type": "text", "text": self.text}] if self.text else []
        blocks += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in self.tool_calls]
        return blocks


class ModelProvider(Protocol):
    name: str
    model: str

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn: ...


class ProviderError(Exception):
    pass
