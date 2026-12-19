"""Protocols, data contracts, and exception hierarchy for TradeGuard Agent Harness."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol, runtime_checkable


class HarnessError(Exception):
    """Base exception for all Agent Harness control failures."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        detail: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail: dict[str, Any] = dict(detail) if detail else {}


class PermissionDeniedError(HarnessError):
    """Raised when a principal attempts a forbidden action or disallowed side effect."""


class BudgetExceededError(HarnessError):
    """Raised when a Harness session exceeds configured steps, tool calls, tokens, cost, or wall time."""


class CircuitBreakerError(HarnessError):
    """Raised when repeated identical tool invocations exceed the circuit breaker threshold."""


class GuardrailError(HarnessError):
    """Raised when input/output guardrails or evidence-source invariants are violated."""


@dataclass(frozen=True)
class ToolSpec:
    """Declarative specification for any tool executed through the Agent Harness."""

    name: str
    action_category: str
    side_effect: str  # "none" | "read" | "draft" | "write" | "external"
    fn: Callable[..., Any]
    timeout_sec: float = 20.0


@dataclass
class VerificationResult:
    """Standardized output from a mandatory deterministic VerificationRunner."""

    readiness: str  # "NOT_ASSESSED" | "NEEDS_REVIEW" | "BLOCKED" | "READY"
    decision: str
    findings: list[dict[str, Any]] = field(default_factory=list)
    engine_used: str = ""
    complete: bool = False
    raw_result: Optional[dict[str, Any]] = None


@runtime_checkable
class VerificationRunner(Protocol):
    """Interface for deterministic verification engines (V1 adapter or S4 Policy Gate)."""

    def verify(
        self,
        payload: dict[str, Any],
        *,
        evidence_sources: Optional[list[dict[str, Any]]] = None,
    ) -> VerificationResult:
        ...
