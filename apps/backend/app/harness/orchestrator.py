"""Agent Harness orchestrator: tool execution gateway and mandatory verification controller."""

from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from app.core.config import HarnessConfig, load_harness_config
from app.harness.audit import HarnessAuditLogger
from app.harness.budget import ExecutionBudget
from app.harness.guardrails import (
    GuardrailScanResult,
    PromptInjectionGuard,
    validate_evidence_sources,
    validate_tool_output,
)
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

_VALID_READINESS = frozenset({"NOT_ASSESSED", "NEEDS_REVIEW", "BLOCKED", "READY"})


@dataclass
class HarnessSession:
    """Mutable per-run execution context tracked by AgentHarness."""

    session_id: str
    run_id: Optional[str]
    principal_type: str
    role: Optional[str]
    actor_id: str
    budget: ExecutionBudget
    audit: HarnessAuditLogger
    verification_result: Optional[VerificationResult] = None
    readiness: str = "NOT_ASSESSED"
    guardrail_alerts: list[dict[str, Any]] = field(default_factory=list)

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable summary of session state, budget, and audit counts."""
        return {
            "session_id": self.session_id,
            "run_id": self.run_id,
            "principal_type": self.principal_type,
            "role": self.role,
            "actor_id": self.actor_id,
            "readiness": self.readiness,
            "verification_complete": bool(
                self.verification_result is not None and self.verification_result.complete
            ),
            "budget": self.budget.snapshot(),
            "audit_summary": self.audit.summary(),
            "halted": self.budget.halted_reason is not None,
            "halted_reason": self.budget.halted_reason,
        }


class AgentHarness:
    """Central control layer enforcing permissions, budget, guardrails, audit, and mandatory verification."""

    def __init__(
        self,
        config: Optional[HarnessConfig] = None,
        *,
        verification_runner: Optional[VerificationRunner] = None,
        store: Any = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config: HarnessConfig = config if config is not None else load_harness_config()
        self.permission_policy = ToolPermissionPolicy(self.config)
        self.guard = PromptInjectionGuard(self.config)
        self.verification_runner: VerificationRunner = (
            verification_runner
            if verification_runner is not None
            else V1VerificationAdapter(
                block_memory_as_evidence=self.config.guardrails.block_memory_as_evidence
            )
        )
        self._store = store
        self._clock = clock

    def start_session(
        self,
        *,
        run_id: Optional[str] = None,
        session_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
        principal_type: str = "agent",
        role: Optional[str] = None,
        actor_id: str = "agent",
        store: Any = None,
    ) -> HarnessSession:
        """Create a new HarnessSession initialized to NOT_ASSESSED with configured budget ceilings."""
        effective_store = store if store is not None else self._store
        budget = ExecutionBudget(self.config, clock=self._clock)
        audit = HarnessAuditLogger(
            session_id=session_id,
            run_id=run_id,
            tenant_id=tenant_id,
            store=effective_store,
        )
        session = HarnessSession(
            session_id=audit.session_id,
            run_id=run_id,
            principal_type=principal_type,
            role=role,
            actor_id=actor_id,
            budget=budget,
            audit=audit,
            readiness="NOT_ASSESSED",
        )
        audit.record(
            event_type="session_started",
            principal_type=principal_type,
            role=role,
            actor_id=actor_id,
            allowed=True,
            reason_code="ok",
            detail={"readiness": "NOT_ASSESSED"},
        )
        return session

    def scan_untrusted(
        self,
        session: HarnessSession,
        content: Any,
        *,
        source_type: str,
    ) -> GuardrailScanResult:
        """Scan untrusted content, isolate it, and emit a redacted guardrail_alert if injection is found."""
        scan = self.guard.scan_untrusted(content, source_type=source_type)
        if scan.detected:
            alert = {
                "source_type": scan.source_type,
                "reason_code": scan.reason_code,
                "matched_patterns": list(scan.matched_patterns),
            }
            session.guardrail_alerts.append(alert)
            session.audit.record(
                event_type="guardrail_alert",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                allowed=True,
                reason_code=scan.reason_code,
                detail=alert,
            )
        return scan

    def execute_tool(
        self,
        session: HarnessSession,
        tool: ToolSpec,
        args: Optional[dict[str, Any]] = None,
        *,
        untrusted_source: Optional[str] = None,
        count_step: bool = True,
    ) -> Any:
        """Execute a tool through permission, guardrail, budget/circuit-breaker, timeout, and audit controls."""
        call_args: dict[str, Any] = dict(args) if args else {}

        # 1. Principal & action permission enforcement
        try:
            self.permission_policy.check(tool, principal_type=session.principal_type)
        except PermissionDeniedError as err:
            session.audit.record(
                event_type="tool_blocked",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                tool_name=tool.name,
                allowed=False,
                reason_code=err.code,
                detail={"args": call_args, "error": err.message},
            )
            raise

        # 2. Prompt injection scan on untrusted inputs (never alters agent permissions)
        effective_source = untrusted_source
        if effective_source is None and isinstance(call_args.get("source_type"), str):
            candidate = call_args["source_type"].strip().lower()
            if candidate in self.guard.untrusted_sources:
                effective_source = candidate
        if effective_source is not None:
            self.scan_untrusted(session, call_args, source_type=effective_source)

        # 3. Budget & circuit-breaker enforcement before execution (check before incrementing steps)
        try:
            session.budget.check_before_call(tool.name, call_args)
            if count_step:
                session.budget.record_step()
        except (BudgetExceededError, CircuitBreakerError) as err:
            session.audit.record(
                event_type="tool_blocked",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                tool_name=tool.name,
                allowed=False,
                reason_code=err.code,
                detail={"args": call_args, "error": err.message},
            )
            raise

        # 4. Execute tool with hard timeout clamped to remaining session wall time
        raw_timeout = tool.timeout_sec
        if (
            raw_timeout is not None
            and not isinstance(raw_timeout, bool)
            and isinstance(raw_timeout, (int, float))
            and math.isfinite(raw_timeout)
            and raw_timeout > 0
        ):
            timeout_sec = float(raw_timeout)
        else:
            timeout_sec = float(self.config.tool_policies.default_timeout_sec)

        remaining_wall = session.budget.config.max_wall_time_sec - session.budget.elapsed_sec
        if remaining_wall > 0:
            timeout_sec = min(timeout_sec, remaining_wall)

        def _account_failed_call() -> None:
            try:
                session.budget.record_tool_call()
            except BudgetExceededError:
                pass

        started = float(self._clock())
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            fut = pool.submit(tool.fn, **call_args)
            result = fut.result(timeout=timeout_sec)
        except FuturesTimeoutError as exc:
            duration_ms = int(max(0.0, float(self._clock()) - started) * 1000)
            _account_failed_call()
            session.audit.record(
                event_type="tool_error",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                tool_name=tool.name,
                allowed=True,
                reason_code="tool_timeout",
                duration_ms=duration_ms,
                detail={"timeout_sec": timeout_sec, "args": call_args},
            )
            raise HarnessError(
                "tool_timeout",
                f"Tool '{tool.name}' timed out after {timeout_sec}s",
                detail={"tool": tool.name, "timeout_sec": timeout_sec},
            ) from exc
        except HarnessError as err:
            duration_ms = int(max(0.0, float(self._clock()) - started) * 1000)
            _account_failed_call()
            session.audit.record(
                event_type="tool_error",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                tool_name=tool.name,
                allowed=False,
                reason_code=err.code,
                duration_ms=duration_ms,
                detail={"error": err.message, "args": call_args},
            )
            raise
        except Exception as exc:  # noqa: BLE001
            duration_ms = int(max(0.0, float(self._clock()) - started) * 1000)
            _account_failed_call()
            session.audit.record(
                event_type="tool_error",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                tool_name=tool.name,
                allowed=True,
                reason_code="tool_execution_error",
                duration_ms=duration_ms,
                detail={"error": f"{type(exc).__name__}: {exc}", "args": call_args},
            )
            raise HarnessError(
                "tool_execution_error",
                f"Tool '{tool.name}' failed: {type(exc).__name__}: {exc}",
                detail={"tool": tool.name},
            ) from exc
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        duration_ms = int(max(0.0, float(self._clock()) - started) * 1000)

        # 5. Output guardrail validation
        try:
            validated = validate_tool_output(result, tool_name=tool.name)
        except GuardrailError as err:
            _account_failed_call()
            session.audit.record(
                event_type="tool_blocked",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                tool_name=tool.name,
                allowed=False,
                reason_code=err.code,
                duration_ms=duration_ms,
                detail={"error": err.message},
            )
            raise

        # 6. Budget consumption accounting (defaults tokens=0, cost_usd=0.0)
        usage = validated.get("usage") if isinstance(validated, dict) else None
        try:
            session.budget.record_tool_call(usage=usage)
        except BudgetExceededError as err:
            session.audit.record(
                event_type="budget_halted",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                tool_name=tool.name,
                allowed=False,
                reason_code=err.code,
                duration_ms=duration_ms,
                detail={"usage": usage or {}, "error": err.message},
            )
            raise

        # 7. Redacted audit log
        session.audit.record(
            event_type="tool_executed",
            principal_type=session.principal_type,
            role=session.role,
            actor_id=session.actor_id,
            tool_name=tool.name,
            allowed=True,
            reason_code="ok",
            duration_ms=duration_ms,
            detail={"args": call_args, "usage": usage or {"tokens": 0, "cost_usd": 0.0}},
        )
        return validated

    def run_mandatory_verification(
        self,
        session: HarnessSession,
        payload: Optional[dict[str, Any]],
        *,
        evidence_sources: Optional[list[dict[str, Any]]] = None,
        runner: Optional[VerificationRunner] = None,
    ) -> VerificationResult:
        """Run deterministic mandatory verification independent of LLM; never return READY on failure."""
        started = float(self._clock())

        if not isinstance(payload, dict) or not payload:
            result = VerificationResult(
                readiness="NOT_ASSESSED",
                decision="not_assessed",
                findings=[
                    {
                        "rule_id": "SYS-001",
                        "check": "system",
                        "outcome": "abstain",
                        "severity": "critical",
                        "subject": "payload",
                        "reason_code": "missing_payload",
                        "message": "Verification payload is missing or empty",
                    }
                ],
                engine_used="harness",
                complete=False,
            )
            session.verification_result = result
            session.readiness = result.readiness
            session.audit.record(
                event_type="verification_failed",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                allowed=False,
                reason_code="missing_payload",
                detail={"readiness": result.readiness},
            )
            return result

        # Invariant #11: reject empty evidence list or experience_memory as transaction evidence
        if evidence_sources is not None:
            if len(evidence_sources) == 0:
                result = VerificationResult(
                    readiness="NOT_ASSESSED",
                    decision="not_assessed",
                    findings=[
                        {
                            "rule_id": "SYS-001",
                            "check": "system",
                            "outcome": "abstain",
                            "severity": "critical",
                            "subject": "evidence",
                            "reason_code": "missing_evidence",
                            "message": "No current transaction evidence provided",
                        }
                    ],
                    engine_used="harness",
                    complete=False,
                )
                session.verification_result = result
                session.readiness = result.readiness
                session.audit.record(
                    event_type="verification_failed",
                    principal_type=session.principal_type,
                    role=session.role,
                    actor_id=session.actor_id,
                    allowed=False,
                    reason_code="missing_evidence",
                    detail={"readiness": result.readiness},
                )
                return result

            try:
                validate_evidence_sources(
                    evidence_sources,
                    block_memory_as_evidence=self.config.guardrails.block_memory_as_evidence,
                )
            except GuardrailError as err:
                result = VerificationResult(
                    readiness="BLOCKED",
                    decision="blocked",
                    findings=[
                        {
                            "rule_id": "SYS-001",
                            "check": "system",
                            "outcome": "abstain",
                            "severity": "critical",
                            "subject": "evidence",
                            "reason_code": err.code,
                            "message": err.message,
                        }
                    ],
                    engine_used="harness",
                    complete=False,
                )
                session.verification_result = result
                session.readiness = result.readiness
                session.audit.record(
                    event_type="verification_blocked",
                    principal_type=session.principal_type,
                    role=session.role,
                    actor_id=session.actor_id,
                    allowed=False,
                    reason_code=err.code,
                    detail={"readiness": result.readiness, "error": err.message},
                )
                return result

        # Invariant #11: also check embedded payload evidence metadata at the orchestrator boundary
        embedded_sources: list[Any] = []
        if "evidence_sources" in payload and payload["evidence_sources"] is not None:
            raw_emb = payload["evidence_sources"]
            embedded_sources.extend(raw_emb if isinstance(raw_emb, list) else [raw_emb])
        if "source_type" in payload:
            embedded_sources.append({"source_type": payload["source_type"]})
        if embedded_sources:
            try:
                validate_evidence_sources(
                    embedded_sources,
                    block_memory_as_evidence=self.config.guardrails.block_memory_as_evidence,
                )
            except GuardrailError as err:
                result = VerificationResult(
                    readiness="BLOCKED",
                    decision="blocked",
                    findings=[
                        {
                            "rule_id": "SYS-001",
                            "check": "system",
                            "outcome": "abstain",
                            "severity": "critical",
                            "subject": "evidence",
                            "reason_code": err.code,
                            "message": err.message,
                        }
                    ],
                    engine_used="harness",
                    complete=False,
                )
                session.verification_result = result
                session.readiness = result.readiness
                session.audit.record(
                    event_type="verification_blocked",
                    principal_type=session.principal_type,
                    role=session.role,
                    actor_id=session.actor_id,
                    allowed=False,
                    reason_code=err.code,
                    detail={"readiness": result.readiness, "error": err.message},
                )
                return result

        # Scan untrusted transaction payload for prompt injection without changing permissions
        self.scan_untrusted(session, payload, source_type="document")

        active_runner = runner if runner is not None else self.verification_runner
        try:
            ver = active_runner.verify(payload, evidence_sources=evidence_sources)
        except Exception as exc:  # noqa: BLE001
            duration_ms = int(max(0.0, float(self._clock()) - started) * 1000)
            result = VerificationResult(
                readiness="BLOCKED",
                decision="blocked",
                findings=[
                    {
                        "rule_id": "SYS-001",
                        "check": "system",
                        "outcome": "abstain",
                        "severity": "critical",
                        "subject": "verification_runner",
                        "reason_code": "verification_error",
                        "message": f"Mandatory verification failed ({type(exc).__name__}): {exc}",
                    }
                ],
                engine_used=getattr(active_runner, "engine_name", "unknown"),
                complete=False,
            )
            session.verification_result = result
            session.readiness = result.readiness
            session.audit.record(
                event_type="verification_failed",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                allowed=False,
                reason_code="verification_error",
                duration_ms=duration_ms,
                detail={"error": f"{type(exc).__name__}: {exc}", "readiness": result.readiness},
            )
            return result

        duration_ms = int(max(0.0, float(self._clock()) - started) * 1000)

        if not isinstance(ver, VerificationResult):
            result = VerificationResult(
                readiness="BLOCKED",
                decision="blocked",
                findings=[
                    {
                        "rule_id": "SYS-001",
                        "check": "system",
                        "outcome": "abstain",
                        "severity": "critical",
                        "subject": "verification_runner",
                        "reason_code": "invalid_verification_result",
                        "message": "Verification runner did not return a VerificationResult",
                    }
                ],
                engine_used="unknown",
                complete=False,
            )
            session.verification_result = result
            session.readiness = result.readiness
            session.audit.record(
                event_type="verification_failed",
                principal_type=session.principal_type,
                role=session.role,
                actor_id=session.actor_id,
                allowed=False,
                reason_code="invalid_verification_result",
                duration_ms=duration_ms,
                detail={"readiness": result.readiness},
            )
            return result

        # Fail-closed invariant: incomplete verification may only yield BLOCKED or NOT_ASSESSED
        if ver.readiness not in _VALID_READINESS or (
            not ver.complete and ver.readiness not in ("BLOCKED", "NOT_ASSESSED")
        ):
            ver = VerificationResult(
                readiness="BLOCKED",
                decision="blocked",
                findings=list(ver.findings)
                + [
                    {
                        "rule_id": "SYS-001",
                        "check": "system",
                        "outcome": "abstain",
                        "severity": "critical",
                        "subject": "verification_runner",
                        "reason_code": "incomplete_verification",
                        "message": "Verification incomplete or invalid readiness; READY/NEEDS_REVIEW denied",
                    }
                ],
                engine_used=ver.engine_used,
                complete=False,
                raw_result=ver.raw_result,
            )

        session.verification_result = ver
        session.readiness = ver.readiness
        session.audit.record(
            event_type="verification_completed" if ver.complete else "verification_incomplete",
            principal_type=session.principal_type,
            role=session.role,
            actor_id=session.actor_id,
            allowed=bool(ver.complete),
            reason_code=ver.readiness.lower(),
            duration_ms=duration_ms,
            detail={
                "readiness": ver.readiness,
                "decision": ver.decision,
                "complete": ver.complete,
                "engine_used": ver.engine_used,
                "finding_count": len(ver.findings),
            },
        )
        return ver
