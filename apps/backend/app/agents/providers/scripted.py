"""Deterministic providers for tests and offline runs.

ScriptedProvider replays a fixed list of turns. PolicyProvider calls a Python
function with the conversation so far -- used for the V1.75 rule scheduler and
for tests that need the "model" to react to tool results.
"""

from __future__ import annotations

import itertools
from typing import Callable

from app.agents.providers.base import ModelTurn, ToolCall

_ids = itertools.count(1)


def call(name: str, **args) -> ToolCall:
    return ToolCall(id=f"tc{next(_ids)}", name=name, input=args)


class ScriptedProvider:
    name = "scripted"

    def __init__(self, turns: list[ModelTurn], model: str = "scripted"):
        self.turns = list(turns)
        self.model = model
        self.seen: list[list[dict]] = []

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        self.seen.append([t["name"] for t in tools])
        return self.turns.pop(0) if self.turns else ModelTurn(text="(script ended)")


class PolicyProvider:
    name = "policy"

    def __init__(self, policy: Callable[[str, list[dict], list[dict]], ModelTurn], model: str = "policy"):
        self.policy = policy
        self.model = model

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        return self.policy(system, messages, tools)
