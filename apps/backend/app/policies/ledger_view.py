"""Masked, shareable view of an Obligation Ledger (S4-A handoff to S3 and S2).

``ledger_sample`` turns one ledger (and, optionally, the Gate verdict and the transaction context) into a plain
dict that can be sent to people who must not see the transaction's data:

* the snapshot it is bound to (``context_hash`` shortened, catalog version, never the tenant or a name);
* per obligation: status; per rule: canonical Rule ID, the V1 code the check emitted, status, effective level,
  subjects (line labels, document types), the evidence it points at (doc id, version, page, field), and the
  actions the catalog allows to close it;
* every NOT_APPLICABLE rule with the condition that made it so.

It never carries amounts, account numbers, names, free-text messages or evidence snippets. The result also goes
through ``core.redaction.redact_obj`` (account / IBAN patterns) as a second line of defence.

Allowed actions come from the catalog closure of the rule (S = fix and re-run, X = authorised verification with
evidence, W = waiver) and the ledger state; they never include "the Agent closes it": the Agent investigates and
proposes, the Gate and a person with authority decide (invariants 1-9). A Critical result is never waivable and a
STALE result only runs again on the current snapshot (RULE-037).

Pure functions, no LLM, no I/O.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.core.redaction import redact_obj
from app.policies import applicability, catalog
from app.policies.catalog import Closure, Obligation
from app.policies.ledger import (
    Ledger, ObligationEntry, ObligationStatus, RuleResult, TOOL_FAILURE_RULE, derive_status,
)
from app.schemas.transaction import ReadinessStatus, Severity, TransactionContext

ST = ObligationStatus

FIX = "fix_source_and_rerun"
VERIFY = "authorised_verification_with_evidence"
WAIVE = "waiver_by_authorised_person_bound_to_snapshot"
RERUN = "rerun_on_current_snapshot"
RUN_CHECK = "harness_runs_mandatory_check"
REVOKE = "revoke_waiver"
FIX_TOOL = "fix_check_tool_and_rerun"


def allowed_actions(r: RuleResult) -> list[str]:
    """What may close this rule result, by the catalog closure and the current state."""
    if not r.applicable or r.status in (ST.NOT_APPLICABLE, ST.PASSED):
        return []
    if r.rule_id == TOOL_FAILURE_RULE:
        return [FIX_TOOL]
    if r.status == ST.PENDING:
        return [RUN_CHECK]
    if r.status == ST.STALE:
        return [RERUN]
    if r.status == ST.WAIVED:
        return [REVOKE]
    spec = catalog.RULES[r.rule_id]
    out = []
    if Closure.FIX in spec.closure:
        out.append(FIX)
    if Closure.VERIFY in spec.closure:
        out.append(VERIFY)
    if Closure.WAIVE in spec.closure and r.level != Severity.CRITICAL:
        out.append(WAIVE)
    return out


def not_applicable_because(ctx: TransactionContext, rule_id: str) -> list[str]:
    """The applicability conditions of ``rule_id`` that do not hold for this transaction."""
    spec = catalog.RULES[rule_id]
    return [f"{c.value}: {catalog.CONDITION_TEXT[c]}" for c in spec.applies_when
            if not applicability.condition_holds(ctx, c)]


_PR_ID = re.compile(r"PR-[0-9A-Za-z]+")


def _evidence(r: RuleResult) -> list[dict[str, Any]]:
    seen, out = set(), []
    for e in r.evidence:
        key = (e.doc_id, e.doc_version, e.page, e.field)
        if key not in seen:
            seen.add(key)
            out.append({"doc_id": _PR_ID.sub("PR-***", e.doc_id), "doc_version": e.doc_version, "page": e.page, "field": e.field})
    return out


def _rule_view(r: RuleResult, ctx: Optional[TransactionContext]) -> dict[str, Any]:
    spec = catalog.RULES.get(r.rule_id)
    view: dict[str, Any] = {
        "rule_id": r.rule_id,
        "v1_code": r.v1_code,
        "title": spec.title if spec else None,
        "status": r.status.value,
        "level": r.level.value if r.level else None,
        "closure": sorted(c.value for c in spec.closure) if spec else [],
        "allowed_actions": allowed_actions(r),
    }
    if not r.applicable:
        view["applicable"] = False
        view["not_applicable_because"] = not_applicable_because(ctx, r.rule_id) if ctx is not None and spec else []
        return view
    if r.open_subjects:
        view["open_subjects"] = list(r.open_subjects)
    if r.missing_subjects:
        view["missing_subjects"] = list(r.missing_subjects)
    ev = _evidence(r)
    if ev:
        view["evidence"] = ev
    if r.subject_waivers or r.waiver_id:
        view["waiver"] = {"id": r.waiver_id, "subjects": sorted(r.subject_waivers)}
    return view


def ledger_from_state(state: dict[str, Any]) -> Optional[Ledger]:
    """The Ledger a stored run was gated on (``state["policy_gate"]["rules"]``), or None if there is none.

    The stored form keeps every obligation with its full rule results; policy conflicts are not stored (they
    show in the Gate reasons). Returns None for a malformed or missing record, never a guess."""
    pg = state.get("policy_gate")
    rules = pg.get("rules") if isinstance(pg, dict) else None
    if not isinstance(rules, dict) or not rules:
        return None
    try:
        obligations = []
        for obl in Obligation:
            results = [RuleResult.model_validate(r) for r in rules.get(obl.value) or []]
            obligations.append(ObligationEntry(id=obl, status=derive_status(results), rule_results=results))
        return Ledger(tenant_id=str(state.get("tenant_id") or ""), transaction_id=str(state.get("transaction_id") or ""),
                      context_hash=str(pg.get("ledger_context_hash") or ""), obligations=obligations)
    except Exception:  # noqa: BLE001 - a record that does not parse is "no ledger", never a partial one
        return None


def six_obligation_problems(ledger: Ledger) -> list[str]:
    """Empty when the ledger holds exactly the six obligations, each once, each with its catalog rules."""
    problems: list[str] = []
    ids = [o.id for o in ledger.obligations]
    for obl in Obligation:
        if ids.count(obl) != 1:
            problems.append(f"{obl.value} appears {ids.count(obl)} times")
    for o in ledger.obligations:
        have = {r.rule_id for r in o.rule_results}
        missing = [s.rule_id for s in catalog.rules_for(o.id) if s.rule_id not in have]
        if missing:
            problems.append(f"{o.id.value} lacks {', '.join(missing)}")
    return problems


def _readiness_name(status: Any) -> str:
    try:
        return ReadinessStatus(status).name
    except ValueError:
        return str(status).upper()


def ledger_sample(ledger: Ledger, ctx: Optional[TransactionContext] = None, *,
                  gate: Any = None, label: Optional[str] = None) -> dict[str, Any]:
    """Masked view of ``ledger``. ``gate`` is a ``GateResult`` or its dict (status, step, reasons)."""
    g = gate.model_dump(mode="json") if hasattr(gate, "model_dump") else gate
    sample: dict[str, Any] = {
        "label": label,
        "snapshot": {"context_hash": ledger.context_hash[:12], "catalog_version": ledger.catalog_version,
                     "catalog_status": catalog.CATALOG_STATUS},
        "gate": ({"readiness": _readiness_name(g.get("status")), "step": g.get("step"), "reasons": list(g.get("reasons") or [])}
                 if g else None),
        "obligations": [
            {"id": o.id.value, "status": o.status.value, "complete": o.complete,
             "rules": [_rule_view(r, ctx) for r in o.rule_results]}
            for o in ledger.obligations
        ],
        "policy_conflicts": [
            {"rule_id": c.rule_id, "obligation": c.obligation.value, "finding_rule_id": c.finding_rule_id,
             "outcome": c.outcome.value, "severity": c.severity.value} for c in ledger.policy_conflicts],
        "six_obligations_ok": not six_obligation_problems(ledger),
    }
    return redact_obj(sample)
