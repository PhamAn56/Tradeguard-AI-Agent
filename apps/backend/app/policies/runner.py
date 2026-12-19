"""S4-03 PolicyGateRunner: V1 check tools -> Obligation Ledger -> independent Gate.

Deterministic and LLM-free (invariant 7). It does not replace the V1 pipeline
(``agents/orchestrator/graph.py``, ``engines/risk_scoring/aggregate.py``), which stays the V1
baseline; it runs the same three tools and judges their findings through the ledger.

``verify`` returns a plain dict with the fields of the S2 harness ``VerificationResult``
(readiness, decision, findings, engine_used, complete, raw_result). The Harness contract itself
(``VerificationRunner`` returning ``VerificationResult``) is met by
``app.policies.harness_adapter.PolicyGateVerificationRunner``; this class does not import ``app.harness``
code except the shared ``StopReason``.

Not done here (harness side, S2): validating ``evidence_sources`` / blocking memory as evidence
(invariants 10-11) happens before the payload reaches a runner.

Server-side lookup (S4-04): ``payment_requests`` finds earlier Payment Requests for the same supplier
and invoice; the result is placed in the context before the checks run and is therefore part of the
``context_hash`` the ledger is bound to. Without it RULE-036 abstains (never "no duplicates").

Reuse (RULE-037, ``policy/cache.py``): with a ``ResultCache`` and a ``policy_version`` the tool findings
are reused only for the same context hash, rule versions and policy version; the ledger and the Gate are
always recomputed, and a run with a failed tool is never cached.

Isolation: the context and its hash are fixed, and the ledger (with its applicability) is created, before
any tool runs; every tool gets a deep copy, so a tool cannot alter the snapshot the verdict is bound to.

Tool failures become a Critical ``SYS-001`` finding whose ``subject`` is the tool name, which the
ledger maps to RULE-028 on every obligation that tool feeds.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Optional, Union

from app.engines import rules
from app.engines import rules as v1_rules
from app.engines.matching.document_check import document_check
from app.engines.normalize import norm_code
from app.engines.payment_risk.amount_check import amount_check, resolve_supplier
from app.engines.payment_risk.beneficiary_check import beneficiary_check
from app.engines.payment_risk.payment_check import payment_check
from app.engines.verification.shipment_check import shipment_check
from app.policies import catalog
from app.policies import ledger as L
from app.policies.cache import ResultCache, result_key
from app.policies.catalog import MANDATORY_TOOLS
from app.harness.stop_reasons import StopReason
from app.policies.gate import GateResult, gate, stop_reason_from_halt
from app.schemas.transaction import (
    Finding, Outcome, PaymentRequestView, ReadinessStatus, Severity, TransactionContext,
)

ENGINE_NAME = "policy_gate_v1"
CheckFn = Callable[[TransactionContext], Any]
_DEFAULT_TOOLS: dict[str, CheckFn] = {
    "document_check": document_check, "shipment_check": shipment_check, "payment_check": payment_check,
    "amount_check": amount_check, "beneficiary_check": beneficiary_check,
}
assert set(_DEFAULT_TOOLS) == set(MANDATORY_TOOLS), "policy lists a mandatory tool the runner cannot run"

# V1 findings that amount_check replaces on the V2 path (one place computes the amount due). They are
# kept in raw_result["superseded_findings"] for audit but never reach the ledger.
SUPERSEDED_V1 = {"payment_check": frozenset({"PAY-006"})}
# (tenant_id, supplier_id, normalised invoice_ref) -> earlier payment requests; built by
# app.policies.payment_context.StorePaymentLookups over the S1 RunStore.find_payment_requests
PaymentRequestLookup = Callable[[str, str, str], list[PaymentRequestView]]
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
                 payment_check_fn: Optional[CheckFn] = None, amount_check_fn: Optional[CheckFn] = None,
                 beneficiary_check_fn: Optional[CheckFn] = None,
                 payment_requests: Optional[PaymentRequestLookup] = None,
                 cache: Optional[ResultCache] = None, policy_version: Optional[str] = None) -> None:
        """The tool functions can be replaced (tests, S3 wiring) but never dropped: the list of tools is
        ``catalog.MANDATORY_TOOLS`` and ``None`` means "use the default". ``cache`` + ``policy_version``
        enable RULE-037 reuse; without a ``policy_version`` nothing is cached."""
        self._lookup = payment_requests
        self._cache = cache
        self._policy_version = policy_version
        override = {"document_check": document_check_fn, "shipment_check": shipment_check_fn,
                    "payment_check": payment_check_fn, "amount_check": amount_check_fn,
                    "beneficiary_check": beneficiary_check_fn}
        self._checks: tuple[tuple[str, CheckFn], ...] = tuple(
            (name, override[name] or _DEFAULT_TOOLS[name]) for name in MANDATORY_TOOLS)

    def _with_lookup(self, ctx: TransactionContext) -> TransactionContext:
        """Fill ``other_payment_requests`` from the server-side lookup (RULE-036).

        The value in the payload is always discarded: it is a lookup result, not client data, so a
        client cannot hide an earlier request by sending an empty list. Without a lookup, or without
        a supplier / invoice reference to look up, it stays None and RULE-036 abstains."""
        found: Optional[list[PaymentRequestView]] = None
        pr = ctx.payment_request
        supplier = resolve_supplier(ctx).supplier  # trusted sources that agree with the request, else None
        refs = {norm_code(r) for r in (pr.invoice_ref if pr else None,
                                       ctx.invoice.invoice_number.value if ctx.invoice else None) if r}
        if self._lookup is not None and supplier and refs:
            try:
                by_id = {}
                for ref in sorted(refs):
                    for o in self._lookup(ctx.tenant_id, supplier, ref):
                        by_id[o.id] = o
                found = list(by_id.values())
            except Exception:  # noqa: BLE001 - an unreadable store means "not looked up", never "none found"
                found = None
        return ctx.model_copy(update={"other_payment_requests": found})

    def _run_checks(self, ctx: TransactionContext) -> tuple[list[Finding], list[Finding], bool]:
        """Run every tool on its own deep copy of the snapshot: a tool can neither change what the
        next tool sees nor what the ledger was bound to."""
        findings: list[Finding] = []
        superseded: list[Finding] = []
        complete = True
        for name, fn in self._checks:
            try:
                out = fn(ctx.model_copy(deep=True))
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
                elif isinstance(item, Finding) and item.rule_id in SUPERSEDED_V1.get(name, ()):
                    superseded.append(item)
                elif isinstance(item, Finding):
                    findings.append(item)
                else:
                    findings.append(_system_finding(name, "invalid_finding",
                                                    f"{name} emitted unsupported finding type {type(item).__name__}"))
                    complete = False
        return findings, superseded, complete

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

        ctx = self._with_lookup(ctx)
        stop = stop_reason if stop_reason is not None else stop_reason_from_halt(halted_reason)
        try:  # snapshot hash and applicability are fixed here, before any tool runs
            base_ledger = L.new_ledger(ctx, context_hash(ctx))
        except Exception as exc:  # noqa: BLE001 - the Gate must never be skipped by a ledger error
            f = _system_finding("ledger", "ledger_error", f"ledger could not be built ({type(exc).__name__})")
            return _result(ReadinessStatus.BLOCKED, [f], False, {"error": "ledger_error"})
        key = (result_key(base_ledger.context_hash, f"{catalog.CATALOG_VERSION}|{v1_rules.CATALOG_VERSION}",
                          self._policy_version) if self._cache is not None else None)
        cached = self._cache.get(key) if key is not None else None
        if cached is not None:
            findings, superseded, checks_ok = cached.findings, cached.superseded, True
        else:
            findings, superseded, checks_ok = self._run_checks(ctx)
            if key is not None and checks_ok and not any(f.rule_id == "SYS-001" for f in findings):
                self._cache.put(key, findings, superseded)
        try:
            ledger = L.apply_findings(base_ledger, findings)
        except Exception as exc:  # noqa: BLE001
            f = _system_finding("ledger", "ledger_error", f"ledger could not be built ({type(exc).__name__})")
            return _result(ReadinessStatus.BLOCKED, [*findings, f], False, {"error": "ledger_error"})
        verdict: GateResult = gate(ledger, stop)
        all_rules_reported = all(r.complete for _, r in ledger.results() if r.applicable)
        raw = {
            "gate": verdict.model_dump(mode="json"),
            "stop_reason": getattr(stop, "value", stop),
            "superseded_findings": [f.model_dump(mode="json") for f in superseded],
            "cache": {"hit": cached is not None, "key": key._asdict() if key is not None else None},
            "ledger": ledger.model_dump(mode="json"),
        }
        return _result(verdict.status, findings, checks_ok and all_rules_reported, raw)
