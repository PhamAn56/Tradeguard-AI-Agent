"""Execution budget and no-progress detection (HAR-006/011, masterplan S2-03 defaults)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from app.harness.stop_reasons import StopReason


@dataclass
class Limits:
    max_steps: int = 15
    max_tokens_in: int = 150_000
    max_seconds: float = 90.0
    max_no_progress: int = 3
    max_denied: int = 3
    read_retries: int = 1


@dataclass
class BudgetCounter:
    limits: Limits = field(default_factory=Limits)
    steps: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    started: float = field(default_factory=time.monotonic)

    def charge(self, tokens_in: int = 0, tokens_out: int = 0) -> None:
        self.steps += 1
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out

    def exceeded(self) -> Optional[str]:
        if self.steps >= self.limits.max_steps:
            return f"{self.steps}/{self.limits.max_steps} steps"
        if self.tokens_in >= self.limits.max_tokens_in:
            return f"{self.tokens_in}/{self.limits.max_tokens_in} input tokens"
        if time.monotonic() - self.started >= self.limits.max_seconds:
            return f"over {self.limits.max_seconds:.0f}s"
        return None

    def as_dict(self) -> dict:
        return {"steps": self.steps, "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "seconds": round(time.monotonic() - self.started, 2),
                "limits": {"steps": self.limits.max_steps, "tokens_in": self.limits.max_tokens_in,
                           "seconds": self.limits.max_seconds}}


@dataclass
class NoProgressDetector:
    """A step with no new read result and no new recorded action counts as no progress."""

    limit: int = 3
    seen: set = field(default_factory=set)
    streak: int = 0

    def observe(self, keys: list[Optional[str]], recorded_action: bool) -> Optional[StopReason]:
        new = [k for k in keys if k and k not in self.seen]
        self.seen.update(k for k in keys if k)
        if new or recorded_action:
            self.streak = 0
        else:
            self.streak += 1
        return StopReason.NO_PROGRESS if self.streak >= self.limit else None
