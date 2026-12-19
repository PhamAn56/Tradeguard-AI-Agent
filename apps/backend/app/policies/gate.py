"""S4-03 independent Policy Gate (BRD v1.3 section 7, RULE-028, HAR-008).

``gate(ledger, stop_reason)`` is a pure function: no LLM, no I/O, deterministic. It reads the
ledger at RULE level (``Ledger.results()`` / ``RuleResult.complete``), never only the obligation
status, because an obligation shows its worst open state and can hide a PENDING rule
(FAILED + PENDING -> FAILED).

Evaluated in this order; the first match wins:

1. empty ledger, an obligation missing / without rules, or a
   catalog check rule absent from its obligation               -> NOT_ASSESSED
2. a Critical rule FAILED / ABSTAIN / STALE, a policy conflict,
   a forged or inconsistent ledger (integrity, below),
   or ``stop_reason == SYSTEM_FAILURE``                         -> BLOCKED
3. an applicable rule PENDING or with a missing subject         -> NOT_ASSESSED
4. an applicable rule not PASSED / WAIVED / NOT_APPLICABLE      -> NEEDS_REVIEW
5. otherwise                                                    -> READY

Ledger integrity (the Gate does not trust the ledger it is handed):

* exactly the six obligations, each once;
* each obligation holds every check rule of ``catalog.rules_for()``, each once, and nothing else
  except RULE-028 (the tool-failure mechanism adds it);
* a mandatory rule (no ``applies_when``) is never NOT_APPLICABLE; ``applicable`` agrees with the status;
* WAIVED needs a rule with closure W, a non-blank ``waiver_id`` and a level below Critical.
  Who may waive, expiry and snapshot binding stay with S2-04.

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

from app.policies import catalog
from app.policies.catalog import Obligation
from app.policies.ledger import CLOSED, TOOL_FAILURE_RULE, Ledger, ObligationEntry, ObligationStatus
from app.harness.stop_reasons import StopReason  # one StopReason for Harness and Gate (S2 owns it)
from app.schemas.transaction import ReadinessStatus, Severity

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


def _missing_structure(ledger: Ledger) -> list[str]:
    """Why the ledger is not complete enough to judge (NOT_ASSESSED)."""
    why = []
    present = {o.id for o in ledger.obligations}
    if not ledger.obligations:
        why.append("ledger is empty")
    absent = [o.value for o in Obligation if o not in present]
    if ledger.obligations and absent:
        why.append(f"obligation missing from ledger: {', '.join(absent)}")
    for o in ledger.obligations:
        if not o.rule_results:
            why.append(f"obligation without rules: {o.id.value}")
        have = {r.rule_id for r in o.rule_results}
        gone = [s.rule_id for s in catalog.rules_for(o.id) if s.rule_id not in have]
        if gone:
            why.append(f"{o.id.value} lacks catalog rules: {', '.join(gone)}")
    return why


def _waiver_problem(r) -> Optional[str]:
    spec = catalog.RULES.get(r.rule_id)
    if spec is None or not spec.waivable:
        return "rule has no waiver (closure without W)"
    if not (r.waiver_id or "").strip():
        return "no waiver_id"
    if r.level == Severity.CRITICAL:
        return "Critical level is never waived"
    return None


def _entry_violations(o: ObligationEntry) -> list[str]:
    out = []
    seen: set[str] = set()
    for r in o.rule_results:
        tag = f"integrity: {o.id.value}/{r.rule_id}"
        if r.rule_id in seen:
            out.append(f"{tag} appears more than once")
        seen.add(r.rule_id)
        spec = catalog.RULES.get(r.rule_id)
        if r.rule_id == TOOL_FAILURE_RULE:
            pass  # allowed extra: added by the tool-failure mechanism
        elif spec is None or spec.kind != catalog.RuleKind.CHECK or spec.obligation != o.id:
            out.append(f"{tag} is not a check rule of this obligation")
            continue
        if (r.status == ObligationStatus.NOT_APPLICABLE) == r.applicable:
            out.append(f"{tag} applicable={r.applicable} contradicts status {r.status.value}")
        if r.status == ObligationStatus.NOT_APPLICABLE and spec is not None and spec.mandatory:
            out.append(f"{tag} is mandatory and cannot be NOT_APPLICABLE")
        if r.status == ObligationStatus.WAIVED and (why := _waiver_problem(r)):
            out.append(f"{tag} waiver invalid: {why}")
    return out


def _integrity_violations(ledger: Ledger) -> list[str]:
    out = []
    ids = [o.id for o in ledger.obligations]
    out += [f"integrity: obligation {i.value} appears more than once" for i in Obligation if ids.count(i) > 1]
    for o in ledger.obligations:
        out += _entry_violations(o)
    return out


def gate(ledger: Ledger, stop_reason: Union[StopReason, str, None] = None) -> GateResult:
    stop, stop_note = _coerce_stop(stop_reason)

    # 1. nothing, or not everything, is in the ledger
    incomplete_ledger = _missing_structure(ledger)
    if incomplete_ledger:
        return GateResult(status=ReadinessStatus.NOT_ASSESSED, reasons=incomplete_ledger, step=1)

    rows = [(obl, r) for obl, r in ledger.results() if r.applicable]

    # 2. Critical open, system failure, or engine/policy conflict
    blocked = _integrity_violations(ledger)
    blocked += [_label(obl, r.rule_id, r.status) for obl, r in rows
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
