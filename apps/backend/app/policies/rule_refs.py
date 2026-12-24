"""Rule codes as evidence (S4-A): one canonical Rule ID, and a citation that must exist in this run.

Two different things carry a code-like string and must not be confused:

* a **rule identifier** -- ``RULE-021`` (canonical, ``policies.catalog``) or the V1 code the check tool emits
  (``PAY-002``, ``engines.rules``). Both name the same rule; ``catalog.V1_TO_RULE`` is the only translation.
* the **evidence** that proves a finding -- a document (``doc_id`` + version + page + field) or an email
  (``email:<id>``). It lives in ``Finding.evidence`` / ``RuleResult.evidence`` and in the run's documents.

A rule identifier is not evidence by itself. The catalog holds forty rules; a run reports only the ones whose
checks ran on its snapshot, and most of those passed. Citing a catalog rule the run never reported ("PAY-007" in
a run with no sender-domain result), or one it reported as PASSED, as the proof of a finding would let an Agent
make up a finding. ``resolve_citation`` therefore accepts a code only when this run reported a **non-passing**
finding for it (FAILED / ABSTAIN / STALE / WAIVED); ``include_passed=True`` also accepts a rule the run reported
as passed (for text that says "this check passed"). A rule never reported, NOT_APPLICABLE or PENDING is refused.

How to read the run:

* ``reported_rules(state)`` -- from the stored run: the findings of ``state["decision"]`` (V1 codes or RULE ids,
  as the tools emitted them) plus the open rules of the stored Policy Gate ledger.
* ``reported_rules_from_ledger(ledger)`` -- from a ``Ledger`` object (rules with a result, policy conflicts).
Both return ``{rule_id: RunRule}``; ``RunRule.finding`` says whether any non-passing finding exists.

Pure functions, no LLM, no I/O. The Agent cannot widen what a run reported; it can only cite from it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.policies import catalog
from app.policies.catalog import RuleKind

_RULE_CODE = re.compile(r"(?:RULE|DOC|SHP|PAY|SYS)-\d{3}")

# A run can only report these kinds of rule: a check rule, or RULE-028 (a tool failure, emitted as SYS-001).
_REPORTABLE = {RuleKind.CHECK}


class RuleRefError(ValueError):
    """A rule code cannot be used as evidence. ``code`` says why (stable, for tools and tests)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class RunRule:
    """What one run reported for one rule."""

    codes: tuple[str, ...]  # as the tools emitted them (V1 code and/or RULE id)
    finding: bool  # at least one non-passing finding (FAILED / ABSTAIN / STALE / WAIVED)


@dataclass(frozen=True)
class RuleRef:
    rule_id: str  # canonical RULE-xxx
    cited_as: str  # exactly what the caller wrote
    emitted_as: tuple[str, ...]  # the codes the run's findings carried for this rule (V1 code or RULE id)
    obligation: str | None  # OBL-xxx the rule belongs to (None for RULE-028)
    finding: bool  # the run reported a non-passing finding for it

    @property
    def v1_code(self) -> str | None:
        return catalog.RULES[self.rule_id].v1_code


def looks_like_rule_code(ref: str) -> bool:
    """True for a string shaped like a rule identifier (V1 or canonical). Says nothing about the catalog."""
    return isinstance(ref, str) and _RULE_CODE.fullmatch(ref.strip()) is not None


def canonical(code: str) -> str | None:
    """Canonical RULE-xxx for a V1 code or a RULE id; ``None`` if the catalog does not know it.

    Case and surrounding spaces are tolerated; nothing else is guessed."""
    if not isinstance(code, str):
        return None
    c = code.strip().upper()
    rid = catalog.V1_TO_RULE.get(c, c)
    return rid if rid in catalog.RULES else None


class _Acc:
    def __init__(self) -> None:
        self.codes: dict[str, set[str]] = {}
        self.finding: dict[str, bool] = {}

    def add(self, code: Any, finding: bool) -> None:
        rid = canonical(code) if isinstance(code, str) else None
        if rid is None:
            return
        self.codes.setdefault(rid, set()).add(code.strip().upper())
        self.finding[rid] = self.finding.get(rid, False) or finding

    def result(self) -> dict[str, RunRule]:
        return {rid: RunRule(tuple(sorted(c)), self.finding[rid]) for rid, c in self.codes.items()}


def _non_pass(f: Mapping[str, Any]) -> bool:
    return str(f.get("outcome", "")).lower() != "pass"


def reported_rules(state: Mapping[str, Any]) -> dict[str, RunRule]:
    """Canonical rule id -> what this stored run reported for it. Empty when the run has no findings."""
    acc = _Acc()
    decision = state.get("decision") if isinstance(state, Mapping) else None
    for f in (decision or {}).get("findings") or []:
        if isinstance(f, Mapping):
            acc.add(f.get("rule_id"), _non_pass(f))
    gate = state.get("policy_gate") if isinstance(state, Mapping) else None
    for entry in ((gate or {}).get("obligations") or {}).values():
        for item in (entry or {}).get("open") or []:  # the stored ledger lists only rules that are not closed
            if isinstance(item, Mapping):
                acc.add(item.get("rule_id"), True)
    return acc.result()


_FINDING_STATUS = {"FAILED", "ABSTAIN", "STALE", "WAIVED"}


def reported_rules_from_ledger(ledger: Any) -> dict[str, RunRule]:
    """Same, from a ``Ledger``: rules with a result (not PENDING, not NOT_APPLICABLE) and policy conflicts."""
    acc = _Acc()
    for _obl, r in ledger.results():
        if not r.applicable or r.status.value == "PENDING":
            continue
        is_finding = r.status.value in _FINDING_STATUS
        acc.add(r.rule_id, is_finding)
        if r.v1_code:
            acc.add(r.v1_code, is_finding)
    for c in ledger.policy_conflicts:
        acc.add(c.finding_rule_id, True)
    return acc.result()


def _resolve(code: str, reported: Mapping[str, RunRule], include_passed: bool) -> RuleRef:
    rid = canonical(code)
    if rid is None:
        raise RuleRefError(f"{code!r} is not a rule in the catalog", code="unknown_rule")
    spec = catalog.RULES[rid]
    if spec.kind not in _REPORTABLE and rid != "RULE-028":
        raise RuleRefError(f"{rid} is a {spec.kind.value} rule; a run never reports a finding for it",
                           code="not_a_finding_rule")
    run_rule = reported.get(rid)
    if run_rule is None:
        raise RuleRefError(f"{rid} (cited as {code!r}) is in the catalog but this run did not report it; "
                           "it cannot be cited as evidence", code="absent_from_run")
    if not run_rule.finding and not include_passed:
        raise RuleRefError(f"{rid} (cited as {code!r}) passed in this run; there is no finding to cite",
                           code="no_finding_in_run")
    return RuleRef(rule_id=rid, cited_as=code, emitted_as=run_rule.codes,
                   obligation=spec.obligation.value if spec.obligation else None, finding=run_rule.finding)


def resolve_citation(code: str, state: Mapping[str, Any], *, include_passed: bool = False) -> RuleRef:
    """The rule a citation names, if this stored run reported a finding for it; otherwise ``RuleRefError``."""
    return _resolve(code, reported_rules(state), include_passed)


def resolve_citation_in_ledger(code: str, ledger: Any, *, include_passed: bool = False) -> RuleRef:
    """Same check against a ``Ledger`` object."""
    return _resolve(code, reported_rules_from_ledger(ledger), include_passed)
