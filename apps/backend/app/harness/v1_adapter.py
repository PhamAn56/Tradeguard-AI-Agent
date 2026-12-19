"""LLM-free V1 deterministic verification adapter implementing VerificationRunner."""

from __future__ import annotations

from typing import Any, Callable, Optional

from app.engines import rules
from app.engines.matching.document_check import document_check
from app.engines.payment_risk.payment_check import payment_check
from app.engines.risk_scoring.aggregate import decide
from app.engines.verification.shipment_check import shipment_check
from app.harness.guardrails import validate_evidence_sources
from app.harness.protocols import GuardrailError, VerificationResult
from app.schemas.transaction import Decision, Finding, Outcome, Severity, TransactionContext

_STATUS_TO_READINESS: dict[str, str] = {
    "ready_for_approval": "READY",
    "needs_review": "NEEDS_REVIEW",
    "blocked": "BLOCKED",
}


def _system_finding(subject: str, reason_code: str, message: str) -> Finding:
    r = rules.get("SYS-001")
    return Finding(
        rule_id=r.rule_id,
        rule_version=r.version,
        check="system",
        outcome=Outcome.ABSTAIN,
        severity=Severity.CRITICAL,
        subject=subject,
        reason_code=reason_code,
        message=message,
    )


def _dump_finding(f: Finding | dict[str, Any]) -> dict[str, Any]:
    if isinstance(f, Finding):
        return f.model_dump(mode="json")
    return dict(f)


class V1VerificationAdapter:
    """Wraps V1 deterministic engines (document/shipment/payment/aggregate) without any LLM."""

    engine_name: str = "v1_adapter"

    def __init__(
        self,
        *,
        document_check_fn: Optional[Callable[[TransactionContext], Any]] = None,
        shipment_check_fn: Optional[Callable[[TransactionContext], Any]] = None,
        payment_check_fn: Optional[Callable[[TransactionContext], Any]] = None,
        aggregate_fn: Optional[Callable[[TransactionContext, list[Finding]], Any]] = None,
        block_memory_as_evidence: bool = True,
    ) -> None:
        self._document_check = document_check_fn or document_check
        self._shipment_check = shipment_check_fn or shipment_check
        self._payment_check = payment_check_fn or payment_check
        self._aggregate = aggregate_fn or decide
        self._block_memory_as_evidence = block_memory_as_evidence

    def verify(
        self,
        payload: dict[str, Any],
        *,
        evidence_sources: Optional[list[dict[str, Any]]] = None,
    ) -> VerificationResult:
        """Execute mandatory V1 checks deterministically; never return READY on missing/failed checks."""
        if not isinstance(payload, dict) or not payload:
            finding = _system_finding(
                "payload",
                "missing_payload",
                "Verification payload is missing or empty; cannot assess readiness",
            )
            return VerificationResult(
                readiness="NOT_ASSESSED",
                decision="not_assessed",
                findings=[_dump_finding(finding)],
                engine_used=self.engine_name,
                complete=False,
            )

        # Invariant #11: validate explicit evidence_sources and any embedded source metadata
        if evidence_sources is not None:
            if len(evidence_sources) == 0:
                finding = _system_finding(
                    "evidence",
                    "missing_evidence",
                    "No current transaction evidence provided; cannot assess readiness",
                )
                return VerificationResult(
                    readiness="NOT_ASSESSED",
                    decision="not_assessed",
                    findings=[_dump_finding(finding)],
                    engine_used=self.engine_name,
                    complete=False,
                )
            try:
                validate_evidence_sources(
                    evidence_sources,
                    block_memory_as_evidence=self._block_memory_as_evidence,
                )
            except GuardrailError as err:
                finding = _system_finding("evidence", err.code, err.message)
                return VerificationResult(
                    readiness="BLOCKED",
                    decision="blocked",
                    findings=[_dump_finding(finding)],
                    engine_used=self.engine_name,
                    complete=False,
                    raw_result={"error": err.code},
                )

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
                    block_memory_as_evidence=self._block_memory_as_evidence,
                )
            except GuardrailError as err:
                finding = _system_finding("evidence", err.code, err.message)
                return VerificationResult(
                    readiness="BLOCKED",
                    decision="blocked",
                    findings=[_dump_finding(finding)],
                    engine_used=self.engine_name,
                    complete=False,
                    raw_result={"error": err.code},
                )

        try:
            ctx = TransactionContext.model_validate(payload)
        except Exception as exc:  # noqa: BLE001
            finding = _system_finding(
                "ingest",
                "invalid_payload",
                f"TransactionContext validation failed ({type(exc).__name__}): {exc}",
            )
            return VerificationResult(
                readiness="NOT_ASSESSED",
                decision="not_assessed",
                findings=[_dump_finding(finding)],
                engine_used=self.engine_name,
                complete=False,
                raw_result={"error": str(exc)},
            )

        foreign = [d.doc_id for d in ctx.all_docs() if d.tenant_id != ctx.tenant_id]
        if foreign:
            finding = _system_finding(
                "tenant_isolation",
                "tenant_violation",
                f"Documents from another tenant detected in context: {foreign}",
            )
            return VerificationResult(
                readiness="BLOCKED",
                decision="blocked",
                findings=[_dump_finding(finding)],
                engine_used=self.engine_name,
                complete=False,
                raw_result={"error": "tenant_violation", "foreign_docs": foreign},
            )

        findings: list[Finding] = []
        complete = True
        checks: tuple[tuple[str, Callable[[TransactionContext], Any]], ...] = (
            ("document_check", self._document_check),
            ("shipment_check", self._shipment_check),
            ("payment_check", self._payment_check),
        )

        for check_name, check_fn in checks:
            try:
                out = check_fn(ctx)
            except Exception as exc:  # noqa: BLE001
                complete = False
                findings.append(
                    _system_finding(
                        check_name,
                        "tool_error",
                        f"{check_name} did not complete ({type(exc).__name__}); result cannot be trusted",
                    )
                )
                continue

            if not isinstance(out, (list, tuple)):
                complete = False
                findings.append(
                    _system_finding(
                        check_name,
                        "missing_check_result",
                        f"{check_name} returned invalid/missing result ({type(out).__name__}); result cannot be trusted",
                    )
                )
                continue

            for item in out:
                if isinstance(item, Finding):
                    findings.append(item)
                elif isinstance(item, dict):
                    try:
                        findings.append(Finding.model_validate(item))
                    except Exception as exc:  # noqa: BLE001
                        complete = False
                        findings.append(
                            _system_finding(
                                check_name,
                                "invalid_finding",
                                f"{check_name} emitted invalid finding schema ({type(exc).__name__}): {exc}",
                            )
                        )
                else:
                    complete = False
                    findings.append(
                        _system_finding(
                            check_name,
                            "invalid_finding",
                            f"{check_name} emitted unsupported finding type {type(item).__name__}",
                        )
                    )

        try:
            decision_obj = self._aggregate(ctx, findings)
        except Exception as exc:  # noqa: BLE001
            findings.append(
                _system_finding(
                    "aggregate",
                    "aggregate_error",
                    f"aggregate failed ({type(exc).__name__}); result cannot be trusted",
                )
            )
            return VerificationResult(
                readiness="BLOCKED",
                decision="blocked",
                findings=[_dump_finding(f) for f in findings],
                engine_used=self.engine_name,
                complete=False,
                raw_result={"error": str(exc)},
            )

        if decision_obj is None:
            findings.append(
                _system_finding(
                    "aggregate",
                    "missing_decision",
                    "aggregate returned None; result cannot be trusted",
                )
            )
            return VerificationResult(
                readiness="BLOCKED",
                decision="blocked",
                findings=[_dump_finding(f) for f in findings],
                engine_used=self.engine_name,
                complete=False,
            )

        if isinstance(decision_obj, Decision):
            raw_decision = decision_obj.model_dump(mode="json")
        elif isinstance(decision_obj, dict):
            raw_decision = dict(decision_obj)
        else:
            findings.append(
                _system_finding(
                    "aggregate",
                    "invalid_decision",
                    f"aggregate returned unsupported decision type {type(decision_obj).__name__}",
                )
            )
            return VerificationResult(
                readiness="BLOCKED",
                decision="blocked",
                findings=[_dump_finding(f) for f in findings],
                engine_used=self.engine_name,
                complete=False,
            )

        decision_status = str(raw_decision.get("status") or "").strip().lower()
        out_findings = raw_decision.get("findings")
        serialized_findings = (
            list(out_findings)
            if isinstance(out_findings, list)
            else [_dump_finding(f) for f in findings]
        )

        if decision_status not in _STATUS_TO_READINESS:
            complete = False
            serialized_findings.append(
                _dump_finding(
                    _system_finding(
                        "aggregate",
                        "invalid_decision_status",
                        f"aggregate returned unknown status '{decision_status}'; result cannot be trusted",
                    )
                )
            )
            readiness = "BLOCKED"
            decision_status = "blocked"
        else:
            readiness = _STATUS_TO_READINESS[decision_status]

        # Fail-closed: never return READY or non-blocked status if any mandatory check was incomplete
        if not complete:
            readiness = "BLOCKED"
            decision_status = "blocked"

        return VerificationResult(
            readiness=readiness,
            decision=decision_status or "blocked",
            findings=serialized_findings,
            engine_used=self.engine_name,
            complete=complete,
            raw_result=raw_decision,
        )
