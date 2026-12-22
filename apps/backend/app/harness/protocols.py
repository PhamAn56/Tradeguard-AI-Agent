"""Protocols, data contracts, and exception hierarchy for TradeGuard Agent Harness."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any, Callable, Optional, Protocol, runtime_checkable

ERROR_CATEGORY_PERMISSION_DENIED = "permission_denied"
ERROR_CATEGORY_INVALID_REFERENCE = "invalid_reference"
ERROR_CATEGORY_STALE_SNAPSHOT = "stale_snapshot"
ERROR_CATEGORY_BUDGET_EXCEEDED = "budget_exceeded"
ERROR_CATEGORY_TOOL_ERROR = "tool_error"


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


class InvalidReferenceError(HarnessError):
    """Raised when evidence, rule, obligation references or tool arguments are invalid or out of scope."""


class StaleSnapshotError(HarnessError):
    """Raised when the execution snapshot no longer matches the latest server-read ledger snapshot."""


def structured_error_payload(
    *,
    error_code: str,
    category: str,
    message: str,
    remediation: str,
    retryable: bool,
) -> dict[str, Any]:
    """Build a structured, agent-actionable error object without leaking cross-tenant data."""
    return {
        "error_code": error_code,
        "category": category,
        "message": message,
        "remediation": remediation,
        "retryable": bool(retryable),
    }


def format_structured_error(
    *,
    error_code: str,
    category: str,
    message: str,
    remediation: str,
    retryable: bool,
) -> str:
    """Serialize a structured error payload to JSON for ToolResult.error compatibility."""
    return json.dumps(
        structured_error_payload(
            error_code=error_code,
            category=category,
            message=message,
            remediation=remediation,
            retryable=retryable,
        ),
        ensure_ascii=False,
    )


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
