"""S4-02 Obligation Ledger: a thin book over the existing Finding (BRD v1.3 section 9, 25.1, 25.5).

* ``new_ledger`` creates all six obligations from policy BEFORE any rule runs:
  applicable rules start PENDING, the rest NOT_APPLICABLE. A rule that never
  reports a result stays PENDING (RULE-029: READY is never inferred from the
  absence of findings). Line-level rules also stay PENDING until every expected
  subject (invoice line, PO line, PL line, required document) is accounted for.
* ``apply_findings`` re-evaluates the ledger from a complete set of findings
  (V1 codes or RULE-xxx ids). Calling it again with the same findings gives the
  same ledger. The effective level comes from the catalog and may be raised by a
  finding, never lowered (``catalog.effective_level``).
* Policy decides applicability. A finding on a NOT_APPLICABLE rule never changes
  its status: it is kept for audit, and a non-passing one is recorded as a
  ``policy_conflict`` (engine and policy disagree) for the Gate to handle.
* ``waive`` / ``revoke_waiver`` keep the active waiver separate from the waiver
  history. Who may waive, expiry and snapshot binding are checked by S2-04; the
  ledger only refuses waivers the catalog forbids.
* A waiver is scoped to a finding: ``waive(..., subject=...)`` covers one open subject of the rule
  (an invoice line, a document), and the rule becomes WAIVED only when every open subject has one.
  Confirming one subject never waives the whole rule. Without ``subject`` the whole rule is waived
  explicitly (all its open subjects at once). A rule id may be a V1 code or the canonical RULE-xxx.

Gate note (S4-03): an obligation's single ``status`` shows the worst open state
and can hide PENDING rules (FAILED + PENDING -> FAILED). The Gate must read the
rule level via ``Ledger.results()`` / ``ObligationEntry.complete``.

Pure functions; no LLM, no I/O. Every function returns a new Ledger.
``input_fingerprint`` and ``policy_version`` are reserved until after the
competition; ``context_hash`` binds the ledger to the transaction snapshot.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from enum import Enum

from pydantic import BaseModel, Field

from app.policies import catalog
from app.policies.applicability import applicable_rules, expected_subjects
from app.policies.catalog import Obligation, RuleKind
from app.schemas.transaction import (
    Evidence,
    Finding,
    Outcome,
    Severity,
    TransactionContext,
)


class ObligationStatus(str, Enum):
    PENDING = "PENDING"
    PASSED = "PASSED"
    FAILED = "FAILED"
    ABSTAIN = "ABSTAIN"
    STALE = "STALE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    WAIVED = "WAIVED"


ST = ObligationStatus
CLOSED = frozenset({ST.PASSED, ST.WAIVED, ST.NOT_APPLICABLE})
OPEN = frozenset({ST.FAILED, ST.ABSTAIN, ST.STALE})
_OUTCOME_STATUS = {Outcome.FAIL: ST.FAILED, Outcome.ABSTAIN: ST.ABSTAIN, Outcome.PASS: ST.PASSED}
_RESULT_RANK = {ST.PENDING: 0, ST.PASSED: 1, ST.ABSTAIN: 2, ST.FAILED: 3}
_LEVEL_RANK = {Severity.INFO: 0, Severity.MINOR: 1, Severity.MAJOR: 2, Severity.CRITICAL: 3}
TOOL_FAILURE_RULE = "RULE-028"


class UnknownRuleError(ValueError):
    """A finding carries a rule id the catalog does not know; it is never silently dropped."""


class WaiverNotAllowedError(ValueError):
    pass


class WaiverRecord(BaseModel):
    waiver_id: str
    ended: str  # why it is no longer active


class PolicyConflict(BaseModel):
    """A non-passing finding on a rule that policy marked NOT_APPLICABLE."""

    rule_id: str
    obligation: Obligation
    finding_rule_id: str
    outcome: Outcome
    severity: Severity
    message: str


class RuleResult(BaseModel):
    rule_id: str
    v1_code: str | None = None
    applicable: bool = True
    status: ObligationStatus
    level: Severity | None = None  # effective level when open, catalog level otherwise
    expected_subjects: list[str] = Field(default_factory=list)
    missing_subjects: list[str] = Field(default_factory=list)
    messages: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    out_of_scope: list[Finding] = Field(default_factory=list)  # findings received while NOT_APPLICABLE
    open_subjects: list[str] = Field(default_factory=list)  # subjects of non-passing findings ("" = none given)
    subject_waivers: dict[str, str] = Field(default_factory=dict)  # subject -> active waiver id (may be partial)
    waiver_id: str | None = None  # active waiver only (all ids joined when waived per subject)
    waived_status: ObligationStatus | None = None  # the open status the active waiver covers
    waiver_history: list[WaiverRecord] = Field(default_factory=list)

    @property
    def is_open(self) -> bool:
        return self.status in OPEN

    @property
    def complete(self) -> bool:
        return self.status != ST.PENDING and not self.missing_subjects


class ObligationEntry(BaseModel):
    """Contract 25.1 ``obligation``; ``rule_results`` carries objects instead of bare ids."""

    id: Obligation
    status: ObligationStatus
    rule_results: list[RuleResult]
    evidence: list[Evidence] = Field(default_factory=list)
    rule_version: str = catalog.CATALOG_VERSION
    policy_version: str | None = None  # reserved (after the competition)
    input_fingerprint: str | None = None  # reserved (after the competition)

    @property
    def complete(self) -> bool:
        """Every applicable rule has a result for every expected subject."""
        return all(r.complete for r in self.rule_results if r.applicable)


class Ledger(BaseModel):
    tenant_id: str
    transaction_id: str
    context_hash: str
    catalog_version: str = catalog.CATALOG_VERSION
    obligations: list[ObligationEntry]
    policy_conflicts: list[PolicyConflict] = Field(default_factory=list)

    def get(self, obligation: Obligation) -> ObligationEntry:
        for o in self.obligations:
            if o.id == obligation:
                return o
        raise KeyError(obligation)

    def results(self) -> Iterator[tuple[Obligation, RuleResult]]:
        for o in self.obligations:
            for r in o.rule_results:
                yield o.id, r

    def rule(self, rule_id: str) -> RuleResult:
        for _, r in self.results():
            if r.rule_id == rule_id:
                return r
        raise KeyError(rule_id)


# ------------------------------------------------------------------------------------------- #
def derive_status(results: list[RuleResult]) -> ObligationStatus:
    """Obligation status from its rule results: worst open state first, then PENDING."""
    states = {r.status for r in results}
    if not states:
        return ST.PENDING  # an obligation with no rules is never "done"
    for s in (ST.FAILED, ST.ABSTAIN, ST.STALE, ST.PENDING):
        if s in states:
            return s
    if states == {ST.NOT_APPLICABLE}:
        return ST.NOT_APPLICABLE
    return ST.WAIVED if ST.WAIVED in states else ST.PASSED


def _refresh(o: ObligationEntry) -> None:
    o.status = derive_status(o.rule_results)
    seen, ev = set(), []
    for r in o.rule_results:
        for e in r.evidence:
            k = (e.doc_id, e.doc_version, e.page, e.field)
            if k not in seen:
                seen.add(k)
                ev.append(e)
    o.evidence = ev


def new_ledger(ctx: TransactionContext, context_hash: str) -> Ledger:
    applies, subs = applicable_rules(ctx), expected_subjects(ctx)
    obligations = []
    for obl in Obligation:
        results = [
            RuleResult(rule_id=r.rule_id, v1_code=r.v1_code, level=r.level, applicable=applies[r.rule_id],
                       status=ST.PENDING if applies[r.rule_id] else ST.NOT_APPLICABLE,
                       expected_subjects=subs.get(r.rule_id, []) if applies[r.rule_id] else [])
            for r in catalog.rules_for(obl)
        ]
        entry = ObligationEntry(id=obl, status=ST.PENDING, rule_results=results)
        _refresh(entry)
        obligations.append(entry)
    return Ledger(tenant_id=ctx.tenant_id, transaction_id=ctx.transaction_id, context_hash=context_hash,
                  obligations=obligations)


# ---- re-evaluation ------------------------------------------------------------------------------ #
def _reset(ledger: Ledger) -> None:
    """Back to the state new_ledger produced; keep only waiver state (same snapshot)."""
    ledger.policy_conflicts = []
    for o in ledger.obligations:
        o.rule_results = [r for r in o.rule_results if r.rule_id != TOOL_FAILURE_RULE]
        for r in o.rule_results:
            spec = catalog.get(r.rule_id)
            r.status = ST.PENDING if r.applicable else ST.NOT_APPLICABLE
            r.level = spec.level
            r.missing_subjects, r.messages, r.evidence, r.out_of_scope = [], [], [], []
            r.open_subjects = []


def _merge(ledger: Ledger, obl: Obligation, r: RuleResult, f: Finding, spec: catalog.RuleSpec,
           seen: dict[str, set]) -> None:
    if not r.applicable:
        r.out_of_scope.append(f)  # policy decides; kept for audit, status stays NOT_APPLICABLE
        if f.outcome != Outcome.PASS:
            ledger.policy_conflicts.append(PolicyConflict(
                rule_id=r.rule_id, obligation=obl, finding_rule_id=f.rule_id, outcome=f.outcome,
                severity=f.severity, message=f.message))
        return
    status = _OUTCOME_STATUS[f.outcome]
    if _RESULT_RANK[status] > _RESULT_RANK[r.status]:
        r.status = status
    if status != ST.PASSED:
        lvl = catalog.effective_level(spec, f.severity)
        if r.level is None or _LEVEL_RANK[lvl] > _LEVEL_RANK[r.level]:
            r.level = lvl
        r.messages.append(f"{f.rule_id}{' ' + f.subject if f.subject else ''}: {f.message}")
        if (f.subject or "") not in r.open_subjects:
            r.open_subjects.append(f.subject or "")
    r.evidence.extend(f.evidence)
    seen.setdefault(r.rule_id, set()).add(f.subject)


def _tool_failure(ledger: Ledger, f: Finding) -> None:
    # unknown tool -> every obligation (fail-closed)
    targets = catalog.TOOL_OBLIGATIONS.get(f.subject or "", tuple(Obligation))
    spec = catalog.get(TOOL_FAILURE_RULE)
    for obl in targets:
        o = ledger.get(obl)
        r = next((x for x in o.rule_results if x.rule_id == spec.rule_id), None)
        if r is None:
            r = RuleResult(rule_id=spec.rule_id, v1_code=spec.v1_code, status=ST.ABSTAIN, level=Severity.CRITICAL)
            o.rule_results.append(r)
        r.messages.append(f"{f.subject or 'unknown tool'}: {f.message}")


def _check_completeness(o: ObligationEntry, seen: dict[str, set], open_subjects: set) -> None:
    """A subject counts if the rule reported it, or another rule of this obligation found it
    not passing (e.g. an unmatched invoice line is not price-checked)."""
    for r in o.rule_results:
        if not r.applicable or not r.expected_subjects:
            continue
        covered = seen.get(r.rule_id, set()) | open_subjects
        r.missing_subjects = [s for s in r.expected_subjects if s not in covered]
        if r.missing_subjects and r.status == ST.PASSED:
            r.status = ST.PENDING


def _cover_with_subject_waivers(r: RuleResult) -> None:
    """After (re-)evaluation: keep the subject waivers that still apply and WAIVE only a fully covered rule."""
    for subj in [x for x in r.subject_waivers if x not in r.open_subjects]:
        r.waiver_history.append(WaiverRecord(waiver_id=r.subject_waivers.pop(subj),
                                             ended=f"subject {subj!r} is no longer open; waiver no longer applies"))
    if r.status in (ST.FAILED, ST.ABSTAIN) and r.level != Severity.CRITICAL:
        if r.open_subjects and all(x in r.subject_waivers for x in r.open_subjects):
            r.waived_status, r.status = r.status, ST.WAIVED
            r.waiver_id = ";".join(sorted(set(r.subject_waivers.values())))
        else:
            r.waiver_id = None  # still open for at least one subject
        return
    for wid in dict.fromkeys(r.subject_waivers.values()):
        r.waiver_history.append(WaiverRecord(waiver_id=wid, ended=f"re-evaluated as {r.status.value}; "
                                                                 "waiver no longer applies"))
    r.subject_waivers, r.waiver_id, r.waived_status = {}, None, None


def _reapply_waiver(r: RuleResult) -> None:
    if r.subject_waivers:
        _cover_with_subject_waivers(r)
        return
    if r.waiver_id is None:
        return
    if r.status in (ST.FAILED, ST.ABSTAIN) and r.level != Severity.CRITICAL:
        r.waived_status, r.status = r.status, ST.WAIVED  # same snapshot: the waiver still covers it
        return
    r.waiver_history.append(WaiverRecord(waiver_id=r.waiver_id,
                                         ended=f"re-evaluated as {r.status.value}; waiver no longer applies"))
    r.waiver_id, r.waived_status = None, None


def accepts_finding(code: str) -> bool:
    """True if ``apply_findings`` can take a finding with this rule id (V1 code or RULE-xxx):
    a catalog check rule, or RULE-028 (tool failure). Callers use it to refuse bad ids up front."""
    rule_id = catalog.V1_TO_RULE.get(code, code)
    if rule_id == TOOL_FAILURE_RULE:
        return True
    spec = catalog.RULES.get(rule_id)
    return spec is not None and spec.kind == RuleKind.CHECK


def apply_findings(ledger: Ledger, findings: Iterable[Finding]) -> Ledger:
    """Re-evaluate the ledger from the complete findings of one run on this snapshot."""
    out = ledger.model_copy(deep=True)
    _reset(out)
    index = {r.rule_id: (o.id, r) for o in out.obligations for r in o.rule_results}
    seen: dict[str, set] = {}
    open_subjects: dict[Obligation, set] = {o.id: set() for o in out.obligations}
    for f in findings:
        rule_id = catalog.V1_TO_RULE.get(f.rule_id, f.rule_id)
        if rule_id == TOOL_FAILURE_RULE:
            _tool_failure(out, f)
            continue
        spec = catalog.RULES.get(rule_id)
        if not accepts_finding(f.rule_id):
            raise UnknownRuleError(f"finding for unknown check rule {f.rule_id!r}")
        obl, r = index[rule_id]
        _merge(out, obl, r, f, spec, seen)
        if r.applicable and f.outcome != Outcome.PASS and f.subject:
            open_subjects[obl].add(f.subject)
    for o in out.obligations:
        _check_completeness(o, seen, open_subjects[o.id])
        for r in o.rule_results:
            _reapply_waiver(r)
        _refresh(o)
    return out


def mark_stale(ledger: Ledger, reason: str) -> Ledger:
    """RULE-037: the results no longer describe the current input, rules or policy.

    Every result that was reported (PASSED / FAILED / ABSTAIN / WAIVED) becomes STALE; PENDING and
    NOT_APPLICABLE stay as they are. A waiver is bound to a snapshot, so it ends here and goes to the
    waiver history. A STALE result is open: Critical blocks, anything else needs review, never READY."""
    out = ledger.model_copy(deep=True)
    for o in out.obligations:
        for r in o.rule_results:
            if not r.applicable or r.status not in (ST.PASSED, ST.FAILED, ST.ABSTAIN, ST.WAIVED):
                continue
            if r.subject_waivers:
                for wid in dict.fromkeys(r.subject_waivers.values()):
                    r.waiver_history.append(WaiverRecord(waiver_id=wid, ended=f"result stale: {reason}"))
                r.subject_waivers, r.waiver_id, r.waived_status = {}, None, None
            elif r.waiver_id is not None:
                r.waiver_history.append(WaiverRecord(waiver_id=r.waiver_id, ended=f"result stale: {reason}"))
                r.waiver_id, r.waived_status = None, None
            r.status = ST.STALE
            r.messages.append(f"stale: {reason}")
        _refresh(o)
    return out


# ---- waivers ----------------------------------------------------------------------------------- #
def waive(ledger: Ledger, rule_id: str, waiver_id: str, subject: str | None = None) -> Ledger:
    """Waive an open rule result. ``rule_id`` is a V1 code or the canonical RULE-xxx id.

    ``subject`` covers one open subject (``""`` = a finding without a subject); the rule is WAIVED only
    when every open subject is covered. ``subject=None`` waives the whole rule, all its open subjects."""
    if not isinstance(waiver_id, str) or not waiver_id.strip():
        raise WaiverNotAllowedError("waiver_id must be a non-empty id")
    rule_id = catalog.V1_TO_RULE.get(rule_id, rule_id)
    spec = catalog.RULES.get(rule_id)
    if spec is None or not spec.waivable:
        raise WaiverNotAllowedError(f"{rule_id} cannot be waived (closure has no W)")
    out = ledger.model_copy(deep=True)
    o = out.get(spec.obligation)
    r = next(x for x in o.rule_results if x.rule_id == rule_id)
    if subject is not None and r.waiver_id is not None and not r.subject_waivers:
        raise WaiverNotAllowedError(f"{rule_id} is already waived as a whole")
    if r.status not in (ST.FAILED, ST.ABSTAIN):
        raise WaiverNotAllowedError(f"{rule_id} is {r.status.value}; only an open FAILED/ABSTAIN result can be waived")
    if r.level == Severity.CRITICAL:
        raise WaiverNotAllowedError(f"{rule_id} is open at Critical level; Critical results are never waived")
    wid = waiver_id.strip()
    if subject is None:
        if r.subject_waivers:
            raise WaiverNotAllowedError(f"{rule_id} already has per-subject waivers; waive the remaining subjects "
                                        "or revoke them first")
        r.waived_status, r.status, r.waiver_id = r.status, ST.WAIVED, wid
    else:
        if subject not in r.open_subjects:
            raise WaiverNotAllowedError(f"{rule_id}: {subject!r} is not an open subject of this rule")
        if subject in r.subject_waivers:
            raise WaiverNotAllowedError(f"{rule_id}: {subject!r} already has an active waiver")
        r.subject_waivers[subject] = wid
        _cover_with_subject_waivers(r)
    _refresh(o)
    return out


def revoke_waiver(ledger: Ledger, rule_id: str, reason: str, subject: str | None = None) -> Ledger:
    """End the active waiver (revoked, expired, snapshot changed): the open result returns.

    With per-subject waivers, ``subject`` ends one of them (none given: all of them)."""
    out = ledger.model_copy(deep=True)
    rule_id = catalog.V1_TO_RULE.get(rule_id, rule_id)
    spec = catalog.get(rule_id)
    o = out.get(spec.obligation)
    r = next(x for x in o.rule_results if x.rule_id == rule_id)
    if r.subject_waivers:
        targets = [subject] if subject is not None else list(r.subject_waivers)
        for subj in targets:
            if subj not in r.subject_waivers:
                raise WaiverNotAllowedError(f"{rule_id}: {subj!r} has no active waiver")
            r.waiver_history.append(WaiverRecord(waiver_id=r.subject_waivers.pop(subj), ended=reason or "revoked"))
        r.waiver_id = None
        if r.status == ST.WAIVED:
            r.status, r.waived_status = r.waived_status or ST.FAILED, None
        _refresh(o)
        return out
    if subject is not None or r.waiver_id is None:
        raise WaiverNotAllowedError(f"{rule_id} has no active waiver")
    r.waiver_history.append(WaiverRecord(waiver_id=r.waiver_id, ended=reason or "revoked"))
    r.status, r.waiver_id, r.waived_status = r.waived_status or ST.FAILED, None, None
    _refresh(o)
    return out
