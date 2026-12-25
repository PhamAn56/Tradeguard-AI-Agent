"""Execution budget enforcement and repeated-call circuit breaker for Agent Harness."""

from __future__ import annotations

import hashlib
import json
import math
import time
from typing import Any, Callable, Optional

from app.core.config import BudgetConfig, HarnessConfig
from app.harness.protocols import BudgetExceededError, CircuitBreakerError


def canonical_call_signature(tool_name: str, args: Any = None) -> str:
    """Compute a deterministic SHA-256 signature for (tool_name, canonical_args)."""
    payload = json.dumps(
        {"tool": tool_name, "args": args},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class CircuitBreaker:
    """Trips when the same tool is invoked repeatedly with identical canonical arguments."""

    def __init__(self, max_repeated_calls: int) -> None:
        if max_repeated_calls <= 0:
            raise ValueError("max_repeated_calls must be > 0")
        self.max_repeated_calls = max_repeated_calls
        self._counts: dict[str, int] = {}
        self.tripped_reason: Optional[str] = None

    def check_and_record(self, tool_name: str, args: Any = None) -> int:
        """Record a call attempt and raise CircuitBreakerError if already tripped or limit exceeded."""
        if self.tripped_reason is not None:
            raise CircuitBreakerError(
                self.tripped_reason,
                "Circuit breaker already tripped; no further tool calls allowed",
                detail={"tool": tool_name, "tripped_reason": self.tripped_reason},
            )
        sig = canonical_call_signature(tool_name, args)
        count = self._counts.get(sig, 0) + 1
        if count > self.max_repeated_calls:
            self.tripped_reason = "circuit_breaker_triggered"
            raise CircuitBreakerError(
                "circuit_breaker_triggered",
                f"Tool '{tool_name}' repeated {count} times with identical args "
                f"(limit {self.max_repeated_calls})",
                detail={
                    "tool": tool_name,
                    "count": count,
                    "limit": self.max_repeated_calls,
                },
            )
        self._counts[sig] = count
        return count


class ExecutionBudget:
    """Tracks and enforces hard limits on steps, tool calls, tokens, cost, wall time, and loops."""

    def __init__(
        self,
        config: BudgetConfig | HarnessConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config: BudgetConfig = config.budget if isinstance(config, HarnessConfig) else config
        self._clock = clock
        self._started_at: float = float(clock())
        self.steps: int = 0
        self.tool_calls: int = 0
        self.tokens: int = 0
        self.cost_usd: float = 0.0
        self.halted_reason: Optional[str] = None
        self.circuit_breaker = CircuitBreaker(self.config.max_repeated_calls)

    @property
    def elapsed_sec(self) -> float:
        return max(0.0, float(self._clock()) - self._started_at)

    def _ensure_not_halted(self) -> None:
        if self.halted_reason is None:
            return
        if self.halted_reason == "circuit_breaker_triggered":
            raise CircuitBreakerError(
                self.halted_reason,
                "Harness session already halted by circuit breaker",
                detail={"halted_reason": self.halted_reason},
            )
        raise BudgetExceededError(
            self.halted_reason,
            f"Harness session already halted: {self.halted_reason}",
            detail={"halted_reason": self.halted_reason},
        )

    def _check_wall_time(self) -> None:
        elapsed = self.elapsed_sec
        if elapsed > self.config.max_wall_time_sec:
            self.halted_reason = "budget_wall_time_exceeded"
            raise BudgetExceededError(
                "budget_wall_time_exceeded",
                f"Wall time {elapsed:.2f}s exceeded limit {self.config.max_wall_time_sec:.2f}s",
                detail={"elapsed_sec": round(elapsed, 4), "limit": self.config.max_wall_time_sec},
            )

    def record_step(self, count: int = 1) -> None:
        """Increment step counter, enforcing positive integer count, max_steps, and wall time."""
        self._ensure_not_halted()
        self._check_wall_time()
        if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
            self.halted_reason = "budget_invalid_usage"
            raise BudgetExceededError(
                "budget_invalid_usage",
                f"Step count must be a positive integer (got {count!r})",
                detail={"count": count},
            )
        if self.steps + count > self.config.max_steps:
            self.halted_reason = "budget_steps_exceeded"
            raise BudgetExceededError(
                "budget_steps_exceeded",
                f"Steps {self.steps + count} exceeded limit {self.config.max_steps}",
                detail={"steps": self.steps + count, "limit": self.config.max_steps},
            )
        self.steps += count

    def check_before_call(self, tool_name: str, args: Any = None) -> None:
        """Verify all budget ceilings and circuit breaker before executing a tool."""
        self._ensure_not_halted()
        self._check_wall_time()

        if self.steps > self.config.max_steps:
            self.halted_reason = "budget_steps_exceeded"
            raise BudgetExceededError(
                "budget_steps_exceeded",
                f"Steps {self.steps} exceeded limit {self.config.max_steps}",
                detail={"steps": self.steps, "limit": self.config.max_steps},
            )

        if self.tool_calls + 1 > self.config.max_tool_calls:
            self.halted_reason = "budget_tool_calls_exceeded"
            raise BudgetExceededError(
                "budget_tool_calls_exceeded",
                f"Tool calls {self.tool_calls + 1} exceeded limit {self.config.max_tool_calls}",
                detail={"tool_calls": self.tool_calls + 1, "limit": self.config.max_tool_calls},
            )

        if self.tokens > self.config.max_tokens:
            self.halted_reason = "budget_tokens_exceeded"
            raise BudgetExceededError(
                "budget_tokens_exceeded",
                f"Tokens {self.tokens} exceeded limit {self.config.max_tokens}",
                detail={"tokens": self.tokens, "limit": self.config.max_tokens},
            )

        if self.cost_usd > self.config.max_cost_usd:
            self.halted_reason = "budget_cost_exceeded"
            raise BudgetExceededError(
                "budget_cost_exceeded",
                f"Cost ${self.cost_usd:.4f} exceeded limit ${self.config.max_cost_usd:.4f}",
                detail={"cost_usd": round(self.cost_usd, 6), "limit": self.config.max_cost_usd},
            )

        try:
            self.circuit_breaker.check_and_record(tool_name, args)
        except CircuitBreakerError:
            self.halted_reason = "circuit_breaker_triggered"
            raise

    def record_tool_call(
        self,
        *,
        tokens: int = 0,
        cost_usd: float = 0.0,
        usage: Optional[dict[str, Any]] = None,
    ) -> None:
        """Record a completed tool call and its token/cost consumption (defaults to 0 / 0.0)."""
        self._ensure_not_halted()

        raw_tokens: Any = tokens
        raw_cost: Any = cost_usd
        if isinstance(usage, dict):
            if "tokens" in usage and usage["tokens"] is not None:
                raw_tokens = usage["tokens"]
            if "cost_usd" in usage and usage["cost_usd"] is not None:
                raw_cost = usage["cost_usd"]

        try:
            if isinstance(raw_tokens, bool) or isinstance(raw_tokens, float):
                raise TypeError("tokens must be an integer")
            used_tokens = int(raw_tokens)
            if isinstance(raw_cost, bool):
                raise TypeError("cost_usd must be a finite number")
            used_cost = float(raw_cost)
        except (TypeError, ValueError) as exc:
            self.halted_reason = "budget_invalid_usage"
            raise BudgetExceededError(
                "budget_invalid_usage",
                f"Tool reported invalid usage metrics: {exc}",
                detail={"tokens": raw_tokens, "cost_usd": raw_cost},
            ) from exc

        if used_tokens < 0 or not math.isfinite(used_cost) or used_cost < 0:
            self.halted_reason = "budget_invalid_usage"
            raise BudgetExceededError(
                "budget_invalid_usage",
                "Tool reported negative or non-finite usage metrics",
                detail={"tokens": used_tokens, "cost_usd": used_cost},
            )

        self.tool_calls += 1
        if self.tool_calls > self.config.max_tool_calls:
            self.halted_reason = "budget_tool_calls_exceeded"
            raise BudgetExceededError(
                "budget_tool_calls_exceeded",
                f"Tool calls {self.tool_calls} exceeded limit {self.config.max_tool_calls}",
                detail={"tool_calls": self.tool_calls, "limit": self.config.max_tool_calls},
            )

        self.tokens += used_tokens
        self.cost_usd += used_cost

        if self.tokens > self.config.max_tokens:
            self.halted_reason = "budget_tokens_exceeded"
            raise BudgetExceededError(
                "budget_tokens_exceeded",
                f"Tokens {self.tokens} exceeded limit {self.config.max_tokens}",
                detail={"tokens": self.tokens, "limit": self.config.max_tokens},
            )

        if self.cost_usd > self.config.max_cost_usd:
            self.halted_reason = "budget_cost_exceeded"
            raise BudgetExceededError(
                "budget_cost_exceeded",
                f"Cost ${self.cost_usd:.4f} exceeded limit ${self.config.max_cost_usd:.4f}",
                detail={"cost_usd": round(self.cost_usd, 6), "limit": self.config.max_cost_usd},
            )

        self._check_wall_time()

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable summary of budget usage and remaining limits."""
        return {
            "steps": self.steps,
            "max_steps": self.config.max_steps,
            "tool_calls": self.tool_calls,
            "max_tool_calls": self.config.max_tool_calls,
            "tokens": self.tokens,
            "max_tokens": self.config.max_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "max_cost_usd": self.config.max_cost_usd,
            "wall_time_sec": round(self.elapsed_sec, 4),
            "max_wall_time_sec": self.config.max_wall_time_sec,
            "max_repeated_calls": self.config.max_repeated_calls,
            "halted": self.halted_reason is not None,
            "halted_reason": self.halted_reason,
        }


# ---------------------------------------------------------------------------
# Model-turn budget used by the V2 tool-use loop (agents/runtime/agent_loop.py).
# BudgetCounter adapts model turns to the session ExecutionBudget, retaining
# input/output token details and supporting standalone provider loop tests.
# ---------------------------------------------------------------------------
from dataclasses import dataclass, field  # noqa: E402

from app.harness.stop_reasons import StopReason  # noqa: E402


@dataclass
class Limits:
    max_steps: int = 15
    max_tokens_in: int = 150_000
    max_tokens_total: int = 200_000
    max_cost_usd: float = 2.0
    max_seconds: float = 90.0
    max_no_progress: int = 3
    max_denied: int = 3
    read_retries: int = 1
    output_reserve_tokens: int = 512
    input_usd_per_mtok: float = 3.0
    output_usd_per_mtok: float = 15.0

    @classmethod
    def from_config(cls, config: HarnessConfig) -> "Limits":
        b = config.budget
        return cls(
            max_steps=b.max_steps,
            max_tokens_in=b.max_tokens,
            max_tokens_total=b.max_tokens,
            max_cost_usd=b.max_cost_usd,
            max_seconds=b.max_wall_time_sec,
        )


@dataclass
class BudgetCounter:
    limits: Limits = field(default_factory=Limits)
    steps: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    started: float = field(default_factory=time.monotonic)
    forced: Optional[str] = None  # set when the tool-call budget (ExecutionBudget) trips

    ledger: Optional[ExecutionBudget] = None

    def charge(self, tokens_in: int = 0, tokens_out: int = 0) -> None:
        self.steps += 1
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out
        turn_cost = (
            (tokens_in / 1_000_000.0) * self.limits.input_usd_per_mtok
            + (tokens_out / 1_000_000.0) * self.limits.output_usd_per_mtok
        )
        self.cost_usd += turn_cost
        if self.ledger:
            self.ledger.tokens += tokens_in + tokens_out
            self.ledger.cost_usd += turn_cost
            try:
                self.ledger.record_step()
            except BudgetExceededError as exc:
                self.forced = exc.message
            self.steps = self.ledger.steps
            if (
                self.ledger.tokens >= self.ledger.config.max_tokens
                or self.tokens_in >= self.limits.max_tokens_in
                or (self.tokens_in + self.tokens_out) >= self.limits.max_tokens_total
                or self.cost_usd >= self.limits.max_cost_usd
            ):
                self.forced = "token/cost budget exhausted"

    def remaining_seconds(self) -> float:
        """Return remaining wall-clock execution seconds (0.0 when expired)."""
        rem = self.limits.max_seconds - (time.monotonic() - self.started)
        if self.ledger:
            ledger_rem = self.ledger.config.max_wall_time_sec - self.ledger.elapsed_sec
            rem = min(rem, ledger_rem)
        return max(0.0, rem)

    def _estimate_cost(self, tokens_in: int, tokens_out: int) -> float:
        return (
            (max(0, tokens_in) / 1_000_000.0) * self.limits.input_usd_per_mtok
            + (max(0, tokens_out) / 1_000_000.0) * self.limits.output_usd_per_mtok
        )

    def pre_call_check(self, estimated_input_tokens: int) -> Optional[str]:
        """Verify remaining token, estimated monetary, step, and wall-time budgets BEFORE a model call.

        Note: monetary checks use configured per-token rate estimates, not exact provider billing.
        """
        over = self.exceeded()
        if over:
            return over
        if self.remaining_seconds() <= 0.0:
            return f"over {self.limits.max_seconds:.0f}s"
        est_in = max(0, estimated_input_tokens)
        if est_in > 0:
            if self.tokens_in + est_in > self.limits.max_tokens_in:
                return (
                    f"pre-call estimated input {self.tokens_in + est_in}"
                    f"/{self.limits.max_tokens_in} input tokens"
                )
            total_needed = self.tokens_in + self.tokens_out + est_in + self.limits.output_reserve_tokens
            if total_needed > self.limits.max_tokens_total:
                return (
                    f"pre-call estimated total {total_needed}"
                    f"/{self.limits.max_tokens_total} total tokens"
                )
        est_call_cost = self._estimate_cost(est_in, self.limits.output_reserve_tokens)
        if self.cost_usd + est_call_cost > self.limits.max_cost_usd:
            return (
                f"pre-call estimated cost ${self.cost_usd + est_call_cost:.4f}"
                f"/${self.limits.max_cost_usd:.4f} limit"
            )
        if self.remaining_output_budget(est_in) <= 0:
            return "zero remaining output token budget"
        return None

    def remaining_output_budget(self, estimated_input_tokens: int = 0) -> int:
        """Compute remaining output tokens allowed by BOTH token and estimated monetary budgets.

        Returns 0 (never forces 1) when remaining token or monetary budget is exhausted.
        """
        est_in = max(0, estimated_input_tokens)
        rem_tok = self.limits.max_tokens_total - (self.tokens_in + self.tokens_out + est_in)
        if self.ledger:
            ledger_rem = self.ledger.config.max_tokens - (self.ledger.tokens + est_in)
            rem_tok = min(rem_tok, ledger_rem)
        if rem_tok <= 0:
            return 0
        rem_usd = self.limits.max_cost_usd - (self.cost_usd + self._estimate_cost(est_in, 0))
        if self.ledger:
            rem_usd = min(rem_usd, self.ledger.config.max_cost_usd - (self.ledger.cost_usd + self._estimate_cost(est_in, 0)))
        if rem_usd <= 0.0:
            return 0
        if self.limits.output_usd_per_mtok > 0.0:
            rem_tok_by_cost = int((rem_usd / self.limits.output_usd_per_mtok) * 1_000_000.0)
            rem_tok = min(rem_tok, rem_tok_by_cost)
        return max(0, rem_tok)

    def capped_max_tokens(self, requested_max_tokens: int, estimated_input_tokens: int = 0) -> int:
        """Cap requested output tokens to remaining budget; returns 0 if no budget remains."""
        rem = self.remaining_output_budget(estimated_input_tokens)
        if rem <= 0 or requested_max_tokens <= 0:
            return 0
        return min(requested_max_tokens, rem)

    def exceeded(self) -> Optional[str]:
        if self.forced:
            return self.forced
        if self.ledger and self.ledger.halted_reason:
            return self.ledger.halted_reason
        if self.steps >= self.limits.max_steps:
            return f"{self.steps}/{self.limits.max_steps} steps"
        if self.tokens_in >= self.limits.max_tokens_in:
            return f"{self.tokens_in}/{self.limits.max_tokens_in} input tokens"
        if (self.tokens_in + self.tokens_out) >= self.limits.max_tokens_total:
            return f"{self.tokens_in + self.tokens_out}/{self.limits.max_tokens_total} total tokens"
        if self.cost_usd >= self.limits.max_cost_usd:
            return f"${self.cost_usd:.4f}/${self.limits.max_cost_usd:.2f} estimated cost"
        if time.monotonic() - self.started >= self.limits.max_seconds:
            return f"over {self.limits.max_seconds:.0f}s"
        return None

    def as_dict(self) -> dict:
        return {
            **(self.ledger.snapshot() if self.ledger else {}),
            "steps": self.steps,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_usd": round(self.cost_usd, 6),
            "estimated_cost_usd": round(self.cost_usd, 6),
            "cost_is_estimated": True,
            "seconds": round(time.monotonic() - self.started, 2),
            "limits": {
                "steps": self.limits.max_steps,
                "tokens_in": self.limits.max_tokens_in,
                "tokens_total": self.limits.max_tokens_total,
                "cost_usd": self.limits.max_cost_usd,
                "seconds": self.limits.max_seconds,
            },
        }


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
