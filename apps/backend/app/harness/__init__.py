"""Controlled Agent Harness core package (Scope S2)."""

from app.harness.audit import HarnessAuditLogger
from app.harness.budget import CircuitBreaker, ExecutionBudget, canonical_call_signature
from app.harness.guardrails import (
    GuardrailScanResult,
    PromptInjectionGuard,
    validate_evidence_sources,
    validate_tool_output,
)
from app.harness.orchestrator import AgentHarness, HarnessSession
from app.harness.permissions import ToolPermissionPolicy
from app.harness.protocols import (
    BudgetExceededError,
    CircuitBreakerError,
    GuardrailError,
    HarnessError,
    PermissionDeniedError,
    ToolSpec,
    VerificationResult,
    VerificationRunner,
)
from app.harness.v1_adapter import V1VerificationAdapter

__all__ = [
    "AgentHarness",
    "BudgetExceededError",
    "CircuitBreaker",
    "CircuitBreakerError",
    "ExecutionBudget",
    "GuardrailError",
    "GuardrailScanResult",
    "HarnessAuditLogger",
    "HarnessError",
    "HarnessSession",
    "PermissionDeniedError",
    "PromptInjectionGuard",
    "ToolPermissionPolicy",
    "ToolSpec",
    "V1VerificationAdapter",
    "VerificationResult",
    "VerificationRunner",
    "canonical_call_signature",
    "validate_evidence_sources",
    "validate_tool_output",
]
