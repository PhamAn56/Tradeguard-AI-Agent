"""S4-03 independent Policy Gate (BRD v1.3 section 7, RULE-028, HAR-008).

``gate(ledger, stop_reason)`` is a pure function: no LLM, no I/O, deterministic. It reads the
ledger at RULE level (``Ledger.results()`` / ``RuleResult.complete``), never only the obligation
status, because an obligation shows its worst open state and can hide a PENDING rule
(FAILED + PENDING -> FAILED).

Evaluated in this order; the first match wins:

1. empty ledger, or an obligation missing / without rules      -> NOT_ASSESSED
2. a Critical rule FAILED / ABSTAIN / STALE, a policy conflict,
   or ``stop_reason == SYSTEM_FAILURE``                         -> BLOCKED
3. an applicable rule PENDING or with a missing subject         -> NOT_ASSESSED
4. an applicable rule not PASSED / WAIVED / NOT_APPLICABLE      -> NEEDS_REVIEW
5. otherwise                                                    -> READY

Step 2 stands before step 3: a Critical finding is reported even while other rules are still
PENDING. Every other stop reason (budget, no progress, policy denied, waiting) can only leave
rules PENDING, which already prevents READY; none of them ever improves the result.
READY never means "pay": a human still approves, bound to the snapshot (invariant 9).

Level used for step 2 is ``RuleResult.level`` (effective level: the higher of catalog and finding;
a V1 downgrade is never inherited).
"""

from __future__ import annotations

from typing import Optional, Union

from pydantic import BaseModel, Field

from app.policies.catalog import Obligation
from app.policies.ledger import CLOSED, Ledger, ObligationStatus
from app.schemas.transaction import ReadinessStatus, Severity, StopReason

ST = ObligationStatus
_OPEN = frozenset({ST.FAILED, ST.ABSTAIN, ST.STALE})


class GateResult(BaseModel):
    status: ReadinessStatus
    reasons: list[str] = Field(default_factory=list)
    step: int  # which step of the formula decided (1..5)


def _coerce_stop(stop_reason: Union[StopReason, str, None]) -> tuple[Optional[StopReason], Optional[str]]:
    """Unknown stop reason fails closed as SYSTEM_FAILURE."""
    if stop_reason is None or isinstance(stop_reason, StopReason):
        return stop_reason, None
    try:
        return StopReason(stop_reason), None
    except ValueError:
        return StopReason.SYSTEM_FAILURE, f"unknown stop reason {stop_reason!r} treated as SYSTEM_FAILURE"


def _label(obl: Obligation, rule_id: str, status: ObligationStatus, extra: str = "") -> str:
    return f"{obl.value}/{rule_id} {status.value}{extra}"


def gate(ledger: Ledger, stop_reason: Union[StopReason, str, None] = None) -> GateResult:
    stop, stop_note = _coerce_stop(stop_reason)

    # 1. nothing, or not everything, is in the ledger
    present = {o.id for o in ledger.obligations}
    absent = [o.value for o in Obligation if o not in present]
    no_rules = [o.id.value for o in ledger.obligations if not o.rule_results]
    if not ledger.obligations or absent or no_rules:
        why = ["ledger is empty"] if not ledger.obligations else []
        why += [f"obligation missing from ledger: {', '.join(absent)}"] if absent else []
        why += [f"obligation without rules: {', '.join(no_rules)}"] if no_rules else []
        return GateResult(status=ReadinessStatus.NOT_ASSESSED, reasons=why, step=1)

    rows = [(obl, r) for obl, r in ledger.results() if r.applicable]

    # 2. Critical open, system failure, or engine/policy conflict
    blocked = [_label(obl, r.rule_id, r.status) for obl, r in rows
               if r.status in _OPEN and r.level == Severity.CRITICAL]
    if stop == StopReason.SYSTEM_FAILURE:
        blocked.append(stop_note or "run ended with SYSTEM_FAILURE")
    blocked += [f"policy conflict: engine reported {c.outcome.value} for {c.finding_rule_id} "
                f"but policy marks {c.rule_id} NOT_APPLICABLE" for c in ledger.policy_conflicts]
    if blocked:
        return GateResult(status=ReadinessStatus.BLOCKED, reasons=blocked, step=2)

    # 3. a rule has not reported, or not for every expected subject
    incomplete = [_label(obl, r.rule_id, r.status,
                         f" (missing: {', '.join(r.missing_subjects)})" if r.missing_subjects else "")
                  for obl, r in rows if not r.complete]
    if incomplete:
        return GateResult(status=ReadinessStatus.NOT_ASSESSED, reasons=incomplete, step=3)

    # 4. complete, but something is still open
    review = [_label(obl, r.rule_id, r.status) for obl, r in rows if r.status not in CLOSED]
    if review:
        return GateResult(status=ReadinessStatus.NEEDS_REVIEW, reasons=review, step=4)

    return GateResult(status=ReadinessStatus.READY,
                      reasons=["every applicable rule is PASSED, WAIVED or NOT_APPLICABLE"], step=5)


def stop_reason_from_halt(halted_reason: Optional[str]) -> Optional[StopReason]:
    """Map the S2 harness ``halted_reason`` to a StopReason. Unknown values fail closed."""
    if halted_reason is None:
        return None
    if halted_reason.startswith("budget_"):
        return StopReason.BUDGET_EXHAUSTED
    if halted_reason == "circuit_breaker_triggered":
        return StopReason.NO_PROGRESS
    return StopReason.SYSTEM_FAILURE
