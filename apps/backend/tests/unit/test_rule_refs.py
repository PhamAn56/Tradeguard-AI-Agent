"""S4-A: a rule code names a rule; it is evidence only if this run reported it.

* a V1 code and the canonical RULE id resolve to the same rule and the same finding;
* a catalog rule that the run never reported is refused as evidence (also through the Agent's control tools);
* a rule identifier is never confused with the document evidence (doc_id / email) that proves a finding.
"""

import copy
import json
from pathlib import Path

import pytest

from app.agents.orchestrator.graph import Engine, default_registry
from app.policies import catalog
from app.policies import ledger as L
from app.policies.rule_refs import (
    RuleRefError, canonical, looks_like_rule_code, reported_rules, reported_rules_from_ledger, resolve_citation,
    resolve_citation_in_ledger,
)
from app.policies.runner import PolicyGateRunner, context_hash
from app.repositories.store import RunStore
from app.schemas.transaction import TransactionContext
from app.tools.registry.case_tools import CaseWorkspace, _refs_ok
from app.tools.registry.registry import ToolDenied

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


@pytest.fixture
def engine():
    return Engine(store=RunStore(), registry=default_registry(backoff_s=0))


def run(engine, name, mutate=None):
    p = json.loads((FIX / f"{name}.json").read_text())
    if mutate:
        mutate(p)
    return engine.run(p)


# ---- one canonical id -------------------------------------------------------------------------- #
def test_every_v1_code_and_its_rule_id_resolve_to_the_same_rule():
    for v1, rid in catalog.V1_TO_RULE.items():
        assert canonical(v1) == rid == canonical(rid)


def test_canonical_tolerates_case_and_spaces_but_guesses_nothing():
    assert canonical(" pay-002 ") == "RULE-021"
    for bad in ("RULE-999", "PAY-999", "RULE-21", "", "payment", None, 21):
        assert canonical(bad) is None


def test_shape_check_is_not_a_catalog_check():
    assert looks_like_rule_code("PAY-999") and looks_like_rule_code("RULE-021")
    assert not looks_like_rule_code("doc-inv-001") and not looks_like_rule_code("email:e3-1")


# ---- the run decides what can be cited --------------------------------------------------------- #
def test_old_and_canonical_code_are_the_same_finding_in_a_case3_run(engine):
    st = run(engine, "case3_beneficiary_change")
    a, b = resolve_citation("PAY-002", st), resolve_citation("RULE-021", st)
    assert a.rule_id == b.rule_id == "RULE-021" and a.obligation == "OBL-BEN"
    assert a.v1_code == "PAY-002" and a.emitted_as == ("PAY-002",)  # the tool emitted the V1 code
    assert (a.cited_as, b.cited_as) == ("PAY-002", "RULE-021")


def test_a_catalog_rule_the_run_never_reported_is_refused(engine):
    st = run(engine, "case1_clean")  # a V1 run: it has no Payment Request, so RULE-035 / 036 never ran
    assert "RULE-036" in catalog.RULES and "RULE-036" not in reported_rules(st)
    for code in ("RULE-036", "RULE-035"):
        with pytest.raises(RuleRefError) as e:
            resolve_citation(code, st)
        assert e.value.code == "absent_from_run"
        with pytest.raises(RuleRefError):  # not even as "this check passed"
            resolve_citation(code, st, include_passed=True)


def test_a_rule_that_passed_is_not_a_finding_to_cite(engine):
    st = run(engine, "case1_clean")  # PAY-007 ran and passed
    assert reported_rules(st)["RULE-026"].finding is False
    for code in ("PAY-007", "RULE-026"):
        with pytest.raises(RuleRefError) as e:
            resolve_citation(code, st)
        assert e.value.code == "no_finding_in_run"
    assert resolve_citation("PAY-007", st, include_passed=True).finding is False  # only as "this check passed"


def test_unknown_and_non_finding_rules_are_refused_with_their_own_reason(engine):
    st = run(engine, "case3_beneficiary_change")
    with pytest.raises(RuleRefError) as e:
        resolve_citation("PAY-999", st)
    assert e.value.code == "unknown_rule"
    for invariant in ("RULE-029", "RULE-033", "RULE-039"):  # invariants / system rules: no check reports them
        with pytest.raises(RuleRefError) as e:
            resolve_citation(invariant, st)
        assert e.value.code == "not_a_finding_rule"


def test_empty_or_malformed_state_cites_nothing():
    for st in ({}, {"decision": None}, {"decision": {"findings": None}}, {"decision": {"findings": ["x", 3, {}]}}):
        assert reported_rules(st) == {}
        with pytest.raises(RuleRefError):
            resolve_citation("RULE-021", st)


# ---- ledger view of the same question ---------------------------------------------------------- #
def _gate_ledger(payload):
    res = PolicyGateRunner().verify(payload)
    return L.Ledger.model_validate(res["raw_result"]["ledger"])


def test_ledger_resolves_the_same_way_and_excludes_pending_and_not_applicable():
    payload = json.loads((FIX / "case3_beneficiary_change.json").read_text())
    payload["payment_terms"] = {**payload.get("payment_terms", {}), "deposit_pct": 0}  # no deposit: RULE-027 is NA
    ledger = _gate_ledger(payload)
    assert resolve_citation_in_ledger("PAY-002", ledger).rule_id == "RULE-021"
    assert resolve_citation_in_ledger("RULE-021", ledger).rule_id == "RULE-021"
    na = {r.rule_id for _, r in ledger.results() if not r.applicable}
    assert "RULE-027" in na
    with pytest.raises(RuleRefError):
        resolve_citation_in_ledger("RULE-027", ledger, include_passed=True)
    pending = {r.rule_id for _, r in ledger.results() if r.applicable and r.status == L.ObligationStatus.PENDING}
    for rid in pending:
        assert rid not in reported_rules_from_ledger(ledger)
    passed = next(r.rule_id for _, r in ledger.results() if r.status == L.ObligationStatus.PASSED)
    with pytest.raises(RuleRefError) as e:
        resolve_citation_in_ledger(passed, ledger)
    assert e.value.code == "no_finding_in_run"


def test_tool_failure_is_citable_as_rule_028():
    payload = json.loads((FIX / "case1_clean.json").read_text())

    def boom(_ctx):
        raise RuntimeError("down")
    ledger = L.Ledger.model_validate(PolicyGateRunner(document_check_fn=boom).verify(payload)["raw_result"]["ledger"])
    assert resolve_citation_in_ledger("SYS-001", ledger).rule_id == "RULE-028"
    assert resolve_citation_in_ledger("RULE-028", ledger).obligation is None


def test_ledger_and_stored_state_agree_on_the_open_rules(engine):
    payload = json.loads((FIX / "case3_beneficiary_change.json").read_text())
    ctx = TransactionContext.model_validate(payload)
    ledger = _gate_ledger(payload)
    assert ledger.context_hash == context_hash(ctx)
    opened = {r.rule_id for _, r in ledger.results() if r.is_open}
    assert opened and opened <= set(reported_rules_from_ledger(ledger))
    st = {"decision": {"findings": [{"rule_id": rid} for rid in opened]}}
    assert opened <= set(reported_rules(st))


# ---- the Agent's control tools use it ---------------------------------------------------------- #
def _ws(state, emails=()):
    return CaseWorkspace(state=state, emails=list(emails))


def test_tool_accepts_old_and_canonical_code_of_a_reported_finding(engine):
    ws = _ws(run(engine, "case3_beneficiary_change"))
    assert _refs_ok(ws, ["PAY-002", "RULE-021"]) == ["PAY-002", "RULE-021"]


def test_tool_refuses_a_rule_without_a_finding_in_this_run(engine):
    ws = _ws(run(engine, "case1_clean"))
    for code in ("RULE-036", "RULE-035"):  # never reported in a V1 run
        with pytest.raises(ToolDenied, match="did not report"):
            _refs_ok(ws, [code])
    for code in ("PAY-007", "RULE-026", "RULE-021"):  # reported, but passed: nothing to cite
        with pytest.raises(ToolDenied, match="passed in this run"):
            _refs_ok(ws, [code])
    ws3 = _ws(run(engine, "case3_beneficiary_change"))
    with pytest.raises(ToolDenied, match="passed in this run"):  # DOC-001 passes in case 3 as well
        _refs_ok(ws3, ["DOC-001"])


def test_tool_still_accepts_a_real_document_as_evidence(engine):
    st = run(engine, "case3_beneficiary_change")
    ws = _ws(st)
    doc_id = st["context"]["invoice"]["doc_id"]
    assert _refs_ok(ws, [doc_id, "PAY-002"]) == [doc_id, "PAY-002"]
    with pytest.raises(ToolDenied, match="unknown evidence"):
        _refs_ok(ws, ["not-a-document"])
    with pytest.raises(ToolDenied):
        _refs_ok(ws, [])


def test_a_rule_code_does_not_stand_in_for_a_document(engine):
    """Both kinds are accepted, but each only as what it is: a doc_id is checked against the run's documents."""
    st = run(engine, "case3_beneficiary_change")
    ws = _ws(copy.deepcopy(st))
    with pytest.raises(ToolDenied):
        _refs_ok(ws, ["doc-that-was-never-uploaded"])
    assert resolve_citation("PAY-002", st).obligation == "OBL-BEN"


# ---- one rule -> obligation map -------------------------------------------------------------------- #
def test_the_interim_view_uses_the_catalog_obligation_for_every_rule():
    """gate_bridge used to keep its own table (SHP-010 sat in OBL-BASE). Now one map: the catalog."""
    from app.agents.runtime.gate_bridge import obligation_of
    for rid, obl in catalog.RULE_TO_OBL.items():
        assert obligation_of(rid) == obl.value
        spec = catalog.RULES[rid]
        if spec.v1_code:
            assert obligation_of(spec.v1_code) == obl.value, spec.v1_code
    assert obligation_of("SHP-010") == "OBL-SHP"  # was OBL-BASE
    assert obligation_of("RULE-025") == obligation_of("PAY-006") == "OBL-AMT"
    assert obligation_of("SYS-001") == "OBL-PR" and obligation_of("XYZ-001") == "OBL-PR"  # unmapped: fail-closed
