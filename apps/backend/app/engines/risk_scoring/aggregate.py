"""E04 -- aggregate findings into one payment-readiness decision.

Pure rules, no LLM:
  * any critical finding that is not PASS            -> BLOCKED
  * any other FAIL, or any ABSTAIN above INFO         -> NEEDS_REVIEW
  * no findings at all                                 -> NOT_ASSESSED (BUG-07: nothing was checked)
  * otherwise                                         -> READY_FOR_APPROVAL
READY never means "pay": a human still approves (F03), and nothing here moves money.
"""

from __future__ import annotations

from collections import Counter

from app.engines.payment_risk.payment_check import callback_checklist
from app.engines.rules import CATALOG_VERSION
from app.schemas.transaction import (
    Decision,
    Finding,
    Outcome,
    ReadinessStatus,
    Severity,
    TransactionContext,
)

_SEV_RANK = {Severity.CRITICAL: 3, Severity.MAJOR: 2, Severity.MINOR: 1, Severity.INFO: 0}
_OUT_RANK = {Outcome.FAIL: 2, Outcome.ABSTAIN: 1, Outcome.PASS: 0}


def dedupe(findings: list[Finding]) -> list[Finding]:
    """Keep one finding per (rule_id, subject): the worst outcome, then highest severity.

    Evidence from duplicates is merged so nothing is lost.
    """
    best: dict[tuple, Finding] = {}
    for f in findings:
        k = f.key
        cur = best.get(k)
        if cur is None:
            best[k] = f
            continue
        a = (_OUT_RANK[f.outcome], _SEV_RANK[f.severity])
        b = (_OUT_RANK[cur.outcome], _SEV_RANK[cur.severity])
        keep, other = (f, cur) if a > b else (cur, f)
        merged = list(dict.fromkeys([*keep.evidence, *other.evidence]))
        best[k] = keep.model_copy(update={"evidence": merged})
    return sorted(
        best.values(),
        key=lambda x: (-_OUT_RANK[x.outcome], -_SEV_RANK[x.severity], x.rule_id, x.subject or ""),
    )


def decide(ctx: TransactionContext, findings: list[Finding]) -> Decision:
    fs = dedupe(findings)
    blocking = [f for f in fs if f.severity == Severity.CRITICAL and f.outcome != Outcome.PASS]
    review = [
        f for f in fs
        if f not in blocking and f.severity != Severity.INFO and f.outcome in (Outcome.FAIL, Outcome.ABSTAIN)
    ]
    if not fs:
        status = ReadinessStatus.NOT_ASSESSED
        reasons = ["No findings were produced; nothing was verified, so readiness is not assessed"]
    elif blocking:
        status = ReadinessStatus.BLOCKED
        reasons = [f"{f.rule_id}: {f.message}" for f in blocking]
    elif review:
        status = ReadinessStatus.NEEDS_REVIEW
        reasons = [f"{f.rule_id}: {f.message}" for f in review]
    else:
        status = ReadinessStatus.READY
        reasons = ["All evaluated rules passed; ready for human approval"]

    counts = Counter(f.outcome.value for f in fs)
    counts.update(f"severity_{f.severity.value}" for f in fs if f.outcome != Outcome.PASS)
    return Decision(
        status=status,
        reasons=reasons,
        findings=fs,
        counts=dict(counts),
        callback_checklist=callback_checklist(ctx, fs),
        rule_catalog_version=CATALOG_VERSION,
    )
