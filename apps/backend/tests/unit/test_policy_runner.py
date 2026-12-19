"""S4-03: PolicyGateRunner -- V1 tools -> ledger -> Gate, returned in VerificationResult shape."""

import json
from pathlib import Path

import pytest

from app.agents.orchestrator.graph import canonical_hash
from app.policies.catalog import Obligation
from app.policies.runner import ENGINE_NAME, PolicyGateRunner
from app.engines.matching.document_check import document_check
from app.harness.stop_reasons import StopReason
from app.schemas.transaction import Finding, Outcome, Severity, TransactionContext

DEV = Path(__file__).resolve().parents[4] / "datasets" / "evaluation" / "v1" / "dev.jsonl"
KEYS = {"readiness", "decision", "findings", "engine_used", "complete", "raw_result"}


def ok_tool(_ctx):
    return []


def boom(_ctx):
    raise RuntimeError("tool crashed")


@pytest.fixture
def clean(raw):
    return json.loads(TransactionContext.model_validate(raw).model_dump_json())


def test_result_has_verification_result_shape(clean):
    res = PolicyGateRunner().verify(clean)
    assert set(res) == KEYS
    assert res["engine_used"] == ENGINE_NAME
    assert res["readiness"] in {"NOT_ASSESSED", "READY", "NEEDS_REVIEW", "BLOCKED"}
    assert res["decision"] == res["readiness"].lower() or res["decision"] in {"ready_for_approval"}
    assert json.dumps(res)  # JSON-serialisable


def test_clean_case_without_a_payment_request_is_blocked_not_ready(clean):
    """S4-04: with no Payment Request (RULE-035) and no history (RULE-036) nothing can be approved."""
    res = PolicyGateRunner().verify(clean)
    assert res["readiness"] == "BLOCKED"
    assert {f["rule_id"] for f in res["findings"] if f["outcome"] == "abstain"} >= {"RULE-035", "RULE-036"}
    pending = {o["id"] for o in res["raw_result"]["ledger"]["obligations"] if o["status"] == "PENDING"}
    assert pending == set(), "every obligation now has a tool; none is left PENDING"


def test_ledger_is_bound_to_context_hash(clean):
    res = PolicyGateRunner().verify(clean)
    assert res["raw_result"]["ledger"]["context_hash"] == canonical_hash(clean)


def test_same_input_same_output(clean):
    a, b = PolicyGateRunner().verify(clean), PolicyGateRunner().verify(clean)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_empty_or_invalid_payload_is_not_assessed():
    for bad in ({}, {"not": "a context"}, None):
        res = PolicyGateRunner().verify(bad)
        assert res["readiness"] == "NOT_ASSESSED" and res["complete"] is False
        assert res["findings"], "the reason must be recorded as a finding"


def test_foreign_tenant_document_is_blocked(raw):
    raw["invoice"]["tenant_id"] = "someone-else"
    res = PolicyGateRunner().verify(json.loads(TransactionContext.model_validate(raw).model_dump_json()))
    assert res["readiness"] == "BLOCKED"


@pytest.mark.parametrize("tool", ["document_check", "shipment_check", "payment_check", "amount_check",
                                  "beneficiary_check"])
def test_tool_failure_is_blocked_never_ready(clean, tool):
    fns = {"document_check_fn": ok_tool, "shipment_check_fn": ok_tool, "payment_check_fn": ok_tool,
           "amount_check_fn": ok_tool, "beneficiary_check_fn": ok_tool}
    fns[f"{tool}_fn"] = boom
    res = PolicyGateRunner(**fns).verify(clean)
    assert res["readiness"] == "BLOCKED"
    assert res["complete"] is False
    assert any(f["rule_id"] == "SYS-001" and f["subject"] == tool for f in res["findings"])


def test_tool_returning_garbage_is_blocked(clean):
    res = PolicyGateRunner(document_check_fn=lambda c: None).verify(clean)
    assert res["readiness"] == "BLOCKED"


def test_tools_returning_nothing_never_ready(clean):
    res = PolicyGateRunner(document_check_fn=ok_tool, shipment_check_fn=ok_tool, payment_check_fn=ok_tool,
                           amount_check_fn=ok_tool, beneficiary_check_fn=ok_tool).verify(clean)
    assert res["readiness"] == "NOT_ASSESSED"


@pytest.mark.parametrize("stop", [StopReason.BUDGET_EXHAUSTED, StopReason.NO_PROGRESS, StopReason.POLICY_DENIED,
                                  StopReason.WAITING_EXTERNAL, StopReason.WAITING_HUMAN])
def test_stop_reason_never_makes_it_ready(clean, stop):
    assert PolicyGateRunner().verify(clean, stop_reason=stop)["readiness"] != "READY"


def test_system_failure_stop_reason_blocks(clean):
    assert PolicyGateRunner().verify(clean, stop_reason=StopReason.SYSTEM_FAILURE)["readiness"] == "BLOCKED"


def test_halted_reason_is_mapped(clean):
    res = PolicyGateRunner().verify(clean, halted_reason="budget_steps_exceeded")
    assert res["raw_result"]["stop_reason"] == "BUDGET_EXHAUSTED"


# ---- V1 dev set: the Gate must not be more permissive than V1 ---------------------------------- #
def _dev_cases():
    return [json.loads(line) for line in DEV.read_text().splitlines() if line.strip()]


def test_gate_never_upgrades_a_v1_blocked_case():
    """If V1 expects BLOCKED the Gate must too (Critical rules are never lost in the ledger)."""
    runner = PolicyGateRunner()
    lost = []
    for case in _dev_cases():
        if case["expected_status"] == "blocked":
            res = runner.verify(case["context"])
            if res["readiness"] != "BLOCKED":
                lost.append((case["case_id"], res["readiness"]))
    assert not lost, lost


def test_v1_dev_cases_have_no_payment_request_so_none_is_ready():
    runner = PolicyGateRunner()
    ready = [c["case_id"] for c in _dev_cases() if runner.verify(c["context"])["readiness"] == "READY"]
    assert not ready, ready


# ---- P2: a finding with an unknown rule id must not crash the runner ---------------------------- #
def _finding(rule_id, outcome=Outcome.FAIL, severity=Severity.MAJOR):
    return Finding(rule_id=rule_id, rule_version="1", check="test", outcome=outcome, severity=severity,
                   message="x", subject="s")


@pytest.mark.parametrize("bad_id", ["ZZZ-999", "RULE-999", "RULE-029", "", "doc-001"])
def test_unknown_rule_id_becomes_system_failure_not_an_exception(clean, bad_id):
    runner = PolicyGateRunner(document_check_fn=lambda c: [_finding(bad_id, Outcome.PASS, Severity.INFO)])
    res = runner.verify(clean)
    assert res["readiness"] == "BLOCKED" and res["complete"] is False
    sys_f = [f for f in res["findings"] if f["rule_id"] == "SYS-001"]
    assert sys_f and sys_f[0]["subject"] == "document_check" and sys_f[0]["reason_code"] == "unknown_rule"
    assert not any(f["rule_id"] == bad_id for f in res["findings"]), "the invalid finding must not reach the ledger"


def test_valid_findings_beside_an_invalid_one_are_kept(clean):
    good = document_check(TransactionContext.model_validate(clean))
    runner = PolicyGateRunner(document_check_fn=lambda c: [*good, _finding("ZZZ-999")])
    res = runner.verify(clean)
    assert res["readiness"] == "BLOCKED"
    assert {f.rule_id for f in good} <= {f["rule_id"] for f in res["findings"]}


def test_unknown_finding_marks_the_tools_obligations(clean):
    res = PolicyGateRunner(payment_check_fn=lambda c: [_finding("ZZZ-999")]).verify(clean)
    marked = {o["id"] for o in res["raw_result"]["ledger"]["obligations"]
              if any(r["rule_id"] == "RULE-028" for r in o["rule_results"])}
    assert marked == {"OBL-BEN", "OBL-AMT"}


def test_unexpected_ledger_error_is_blocked_not_raised(clean, monkeypatch):
    def broken(ledger, findings):
        raise RuntimeError("boom")
    monkeypatch.setattr("app.policies.runner.L.apply_findings", broken)
    res = PolicyGateRunner().verify(clean)
    assert res["readiness"] == "BLOCKED" and res["complete"] is False
    assert any(f["rule_id"] == "SYS-001" and f["subject"] == "ledger" for f in res["findings"])
