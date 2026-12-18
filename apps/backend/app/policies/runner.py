"""S4-03 PolicyGateRunner: V1 check tools -> Obligation Ledger -> independent Gate.

Deterministic and LLM-free (invariant 7). It does not replace the V1 pipeline
(``agents/orchestrator/graph.py``, ``engines/risk_scoring/aggregate.py``), which stays the V1
baseline; it runs the same three tools and judges their findings through the ledger.

``verify`` returns a plain dict with the fields of the S2 harness ``VerificationResult``
(readiness, decision, findings, engine_used, complete, raw_result), so S2 can wrap it without
this module importing ``app.harness`` (that branch is not merged yet). Plugging it into the
harness and the ``GET /api/payment-requests/{id}/ledger`` endpoint is a later PR.

Not done here (harness side, S2): validating ``evidence_sources`` / blocking memory as evidence
(invariants 10-11) happens before the payload reaches a runner.

Tool failures become a Critical ``SYS-001`` finding whose ``subject`` is the tool name, which the
ledger maps to RULE-028 on every obligation that tool feeds.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Optional, Union

from app.engines import rules
from app.engines.matching.document_check import document_check
from app.engines.payment_risk.payment_check import payment_check
from app.engines.verification.shipment_check import shipment_check
from app.policies import ledger as L
from app.policies.gate import GateResult, gate, stop_reason_from_halt
from app.schemas.transaction import Finding, Outcome, ReadinessStatus, Severity, StopReason, TransactionContext

ENGINE_NAME = "policy_gate_v1"
CheckFn = Callable[[TransactionContext], Any]
_DECISION = {
    ReadinessStatus.NOT_ASSESSED: "not_assessed",
    ReadinessStatus.READY: "ready_for_approval",
    ReadinessStatus.NEEDS_REVIEW: "needs_review",
    ReadinessStatus.BLOCKED: "blocked",
}


def context_hash(ctx: TransactionContext) -> str:
    """Same value as the V1 run's ``canonical_hash`` of the ingested context (tested to match)."""
    blob = json.dumps(ctx.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _system_finding(subject: str, reason_code: str, message: str) -> Finding:
    r = rules.get("SYS-001")
    return Finding(rule_id=r.rule_id, rule_version=r.version, check="system", outcome=Outcome.ABSTAIN,
                   severity=Severity.CRITICAL, subject=subject, reason_code=reason_code, message=message)


def _result(status: ReadinessStatus, findings: list[Finding], complete: bool,
            raw: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    return {
        "readiness": status.name,
        "decision": _DECISION[status],
        "findings": [f.model_dump(mode="json") for f in findings],
        "engine_used": ENGINE_NAME,
        "complete": complete,
        "raw_result": raw,
    }


class PolicyGateRunner:
    engine_name = ENGINE_NAME

    def __init__(self, *, document_check_fn: Optional[CheckFn] = None, shipment_check_fn: Optional[CheckFn] = None,
                 payment_check_fn: Optional[CheckFn] = None) -> None:
        self._checks: tuple[tuple[str, CheckFn], ...] = (
            ("document_check", document_check_fn or document_check),
            ("shipment_check", shipment_check_fn or shipment_check),
            ("payment_check", payment_check_fn or payment_check),
        )

    def _run_checks(self, ctx: TransactionContext) -> tuple[list[Finding], bool]:
        findings: list[Finding] = []
        complete = True
        for name, fn in self._checks:
            try:
                out = fn(ctx)
            except Exception as exc:  # noqa: BLE001 - any tool failure must close the gate
                findings.append(_system_finding(name, "tool_error", f"{name} did not complete ({type(exc).__name__})"))
                complete = False
                continue
            if not isinstance(out, (list, tuple)):
                findings.append(_system_finding(name, "missing_check_result",
                                                f"{name} returned no usable result ({type(out).__name__})"))
                complete = False
                continue
            for item in out:
                if isinstance(item, Finding) and not L.accepts_finding(item.rule_id):
                    # an id the catalog does not know must not reach the ledger (it would raise)
                    findings.append(_system_finding(name, "unknown_rule",
                                                    f"{name} emitted a finding for unknown rule {item.rule_id!r}"))
                    complete = False
                elif isinstance(item, Finding):
                    findings.append(item)
                else:
                    findings.append(_system_finding(name, "invalid_finding",
                                                    f"{name} emitted unsupported finding type {type(item).__name__}"))
                    complete = False
        return findings, complete

    def verify(self, payload: Any, *, evidence_sources: Optional[list[dict[str, Any]]] = None,
               stop_reason: Union[StopReason, str, None] = None,
               halted_reason: Optional[str] = None) -> dict[str, Any]:
        """Run the checks and the Gate. ``evidence_sources`` is accepted for the harness protocol
        and is validated by the harness before this call. ``halted_reason`` (harness) is mapped
        to a StopReason; an explicit ``stop_reason`` wins."""
        if not isinstance(payload, dict) or not payload:
            f = _system_finding("payload", "missing_payload", "Verification payload is missing or empty")
            return _result(ReadinessStatus.NOT_ASSESSED, [f], False)
        try:
            ctx = TransactionContext.model_validate(payload)
        except Exception as exc:  # noqa: BLE001
            f = _system_finding("ingest", "invalid_payload",
                                f"TransactionContext validation failed ({type(exc).__name__})")
            return _result(ReadinessStatus.NOT_ASSESSED, [f], False)
        foreign = [d.doc_id for d in ctx.all_docs() if d.tenant_id != ctx.tenant_id]
        if foreign:
            f = _system_finding("tenant_isolation", "tenant_violation",
                                f"Documents from another tenant in context: {foreign}")
            return _result(ReadinessStatus.BLOCKED, [f], False, {"error": "tenant_violation"})

        findings, checks_ok = self._run_checks(ctx)
        stop = stop_reason if stop_reason is not None else stop_reason_from_halt(halted_reason)
        try:
            ledger = L.apply_findings(L.new_ledger(ctx, context_hash(ctx)), findings)
        except Exception as exc:  # noqa: BLE001 - the Gate must never be skipped by a ledger error
            f = _system_finding("ledger", "ledger_error", f"ledger could not be built ({type(exc).__name__})")
            return _result(ReadinessStatus.BLOCKED, [*findings, f], False, {"error": "ledger_error"})
        verdict: GateResult = gate(ledger, stop)
        all_rules_reported = all(r.complete for _, r in ledger.results() if r.applicable)
        raw = {
            "gate": verdict.model_dump(mode="json"),
            "stop_reason": getattr(stop, "value", stop),
            "ledger": ledger.model_dump(mode="json"),
        }
        return _result(verdict.status, findings, checks_ok and all_rules_reported, raw)
