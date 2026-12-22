"""Controlled Agent Harness (Scope S2, owner Hiệp). Canonical for the V2 runtime: the S3 tool-use
loop dispatches every tool call through AgentHarness.execute_tool (see agents/runtime/service.py).
"""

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
    InvalidReferenceError,
    PermissionDeniedError,
    StaleSnapshotError,
    ToolSpec,
    VerificationResult,
    VerificationRunner,
    format_structured_error,
    structured_error_payload,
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
    "InvalidReferenceError",
    "PermissionDeniedError",
    "PromptInjectionGuard",
    "StaleSnapshotError",
    "ToolPermissionPolicy",
    "ToolSpec",
    "V1VerificationAdapter",
    "VerificationResult",
    "VerificationRunner",
    "canonical_call_signature",
    "format_structured_error",
    "structured_error_payload",
    "validate_evidence_sources",
    "validate_tool_output",
]
