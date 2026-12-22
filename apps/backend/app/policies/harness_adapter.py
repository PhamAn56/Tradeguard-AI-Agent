"""S4 -> S2 adapter: the Policy Gate as the Harness ``VerificationRunner`` (BRD 7, invariants 7, 8, 10, 11).

``PolicyGateRunner.verify`` returns a plain dict. The Harness orchestrator
(``app.harness.orchestrator.run_mandatory_verification``) wants an object that satisfies
``app.harness.protocols.VerificationRunner`` and returns a ``VerificationResult``. This module is the
single place that makes the two meet; neither side changes shape:

* the dict keeps the exact field names of ``VerificationResult``
  (readiness, decision, findings, engine_used, complete, raw_result);
* ``PolicyGateVerificationRunner.verify(payload, *, evidence_sources=None)`` has the protocol signature
  (it also takes the optional ``stop_reason`` / ``halted_reason`` the Gate understands).

The same evidence guards as ``V1VerificationAdapter`` run first, so the Gate is a drop-in replacement
for the V1 adapter: no evidence at all is NOT_ASSESSED, experience memory or an unknown source as
transaction evidence is BLOCKED (invariants 10-11). The Gate itself never reads those sources.

Fail closed: whatever the runner returns, a result that is not complete can only be BLOCKED or
NOT_ASSESSED; the Harness enforces the same rule again on its side.
"""

from __future__ import annotations

from typing import Any, Optional, Union

from app.harness.guardrails import validate_evidence_sources
from app.harness.protocols import GuardrailError, VerificationResult
from app.schemas.stop_reasons import StopReason
from app.policies.runner import ENGINE_NAME, PolicyGateRunner

_RESULT_FIELDS = ("readiness", "decision", "findings", "engine_used", "complete", "raw_result")
_FAIL_CLOSED = ("BLOCKED", "NOT_ASSESSED")


def _system_result(readiness: str, subject: str, reason_code: str, message: str, *, raw: Optional[dict] = None
                   ) -> VerificationResult:
    return VerificationResult(
        readiness=readiness, decision=readiness.lower(), engine_used=ENGINE_NAME, complete=False, raw_result=raw,
        findings=[{"rule_id": "SYS-001", "check": "system", "outcome": "abstain", "severity": "critical",
                   "subject": subject, "reason_code": reason_code, "message": message}])


def to_verification_result(result: dict[str, Any]) -> VerificationResult:
    """``PolicyGateRunner.verify`` dict -> Harness ``VerificationResult`` (no value is changed).

    A dict without all the fields, or with a readiness that is READY / NEEDS_REVIEW while ``complete`` is
    False, is refused as BLOCKED: it is never repaired into something more permissive."""
    if not isinstance(result, dict) or any(k not in result for k in _RESULT_FIELDS):
        return _system_result("BLOCKED", "policy_gate", "invalid_gate_result",
                              "The Policy Gate returned a result that is not a VerificationResult")
    out = VerificationResult(**{k: result[k] for k in _RESULT_FIELDS})
    if out.readiness not in ("NOT_ASSESSED", "NEEDS_REVIEW", "BLOCKED", "READY"):
        return _system_result("BLOCKED", "policy_gate", "invalid_gate_result",
                              f"The Policy Gate returned an unknown readiness {out.readiness!r}")
    if not out.complete and out.readiness not in _FAIL_CLOSED:
        return _system_result("BLOCKED", "policy_gate", "incomplete_verification",
                              "Verification incomplete; READY / NEEDS_REVIEW denied", raw=out.raw_result)
    return out


class PolicyGateVerificationRunner:
    """The S4 Policy Gate behind the S2 ``VerificationRunner`` protocol."""

    engine_name: str = ENGINE_NAME

    def __init__(self, runner: Optional[PolicyGateRunner] = None, *, block_memory_as_evidence: bool = True) -> None:
        self._runner = runner if runner is not None else PolicyGateRunner()
        self._block_memory_as_evidence = block_memory_as_evidence

    def _evidence_problem(self, payload: dict[str, Any], evidence_sources: Optional[list[dict[str, Any]]]
                          ) -> Optional[VerificationResult]:
        """Invariants 10-11: only current transaction evidence counts, never memory (same rule as V1)."""
        if evidence_sources is not None:
            if len(evidence_sources) == 0:
                return _system_result("NOT_ASSESSED", "evidence", "missing_evidence",
                                      "No current transaction evidence provided; cannot assess readiness")
            sources: list[Any] = list(evidence_sources)
        else:
            sources = []
        embedded = payload.get("evidence_sources")
        if embedded is not None:
            sources.extend(embedded if isinstance(embedded, list) else [embedded])
        if "source_type" in payload:
            sources.append({"source_type": payload["source_type"]})
        if not sources:
            return None
        try:
            validate_evidence_sources(sources, block_memory_as_evidence=self._block_memory_as_evidence)
        except GuardrailError as err:
            return _system_result("BLOCKED", "evidence", err.code, err.message, raw={"error": err.code})
        return None

    def verify(self, payload: dict[str, Any], *, evidence_sources: Optional[list[dict[str, Any]]] = None,
               stop_reason: Union[StopReason, str, None] = None,
               halted_reason: Optional[str] = None) -> VerificationResult:
        if not isinstance(payload, dict) or not payload:
            return _system_result("NOT_ASSESSED", "payload", "missing_payload",
                                  "Verification payload is missing or empty; cannot assess readiness")
        if (problem := self._evidence_problem(payload, evidence_sources)) is not None:
            return problem
        return to_verification_result(
            self._runner.verify(payload, evidence_sources=evidence_sources, stop_reason=stop_reason,
                                halted_reason=halted_reason))
