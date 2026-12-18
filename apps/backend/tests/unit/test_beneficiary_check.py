"""S4-06 review: V2 beneficiary integrity (RULE-020 / RULE-021) and runner isolation.

V1 payment_check is unchanged and still accepts a blank approver or a blank master account; on the V2
path beneficiary_check refuses them, and the ledger takes the worst result per rule.
"""

import json
from decimal import Decimal

import pytest

from conftest import build
from app.engines.payment_risk.beneficiary_check import beneficiary_check
from app.engines.payment_risk.payment_check import payment_check
from app.policies import catalog
from app.policies.catalog import Obligation
from app.policies.runner import PolicyGateRunner, context_hash
from app.repositories.store import RunStore
from app.schemas.transaction import Outcome, Severity, TransactionContext
from test_bec_gate import DEV, runner, with_payment_data

BLANKS = ["", " ", "   ", "\t", "\u00a0", "--", " - "]


def dev_case(scenario):
    return next(json.loads(l)["context"] for l in DEV.read_text().splitlines() if json.loads(l)["scenario"] == scenario)


@pytest.fixture
def verified_change():
    return with_payment_data(dev_case("verified_change"))


@pytest.fixture
def clean():
    return with_payment_data(dev_case("clean"))


def of(findings, rule_id):
    got = [f for f in findings if f.rule_id == rule_id]
    assert len(got) == 1, [f.rule_id for f in findings]
    return got[0]


def rule_result(res, rule_id):
    return next(r for o in res["raw_result"]["ledger"]["obligations"] for r in o["rule_results"]
                if r["rule_id"] == rule_id)


# ---- baseline completeness (RULE-020) ----------------------------------------------------------- #
def test_complete_baseline_passes(clean):
    f = of(beneficiary_check(build(clean)), "RULE-020")
    assert f.outcome == Outcome.PASS


def test_missing_baseline_fails(clean):
    clean["verified_beneficiary"] = None
    f = of(beneficiary_check(build(clean)), "RULE-020")
    assert f.outcome == Outcome.FAIL and f.severity == Severity.CRITICAL and f.reason_code == "missing_baseline"


@pytest.mark.parametrize("field", ["account_number", "beneficiary_name", "verified_by"])
@pytest.mark.parametrize("blank", BLANKS)
def test_blank_baseline_field_fails(clean, field, blank):
    clean["verified_beneficiary"][field] = blank
    f = of(beneficiary_check(build(clean)), "RULE-020")
    assert f.outcome == Outcome.FAIL and f.severity == Severity.CRITICAL
    assert f.reason_code == "incomplete_baseline" and field in f.message


def test_verified_by_none_is_refused_too(clean):
    clean["verified_beneficiary"]["verified_by"] = None
    assert of(beneficiary_check(build(clean)), "RULE-020").outcome == Outcome.FAIL


def test_message_does_not_leak_the_account(clean):
    clean["verified_beneficiary"]["beneficiary_name"] = " "
    f = of(beneficiary_check(build(clean)), "RULE-020")
    assert clean["verified_beneficiary"]["account_number"] not in f.message


# ---- account change verification (RULE-021) ---------------------------------------------------- #
def test_valid_change_passes(verified_change):
    f = of(beneficiary_check(build(verified_change)), "RULE-021")
    assert f.outcome == Outcome.PASS


@pytest.mark.parametrize("blank", BLANKS + [None])
def test_blank_approver_fails_021(verified_change, blank):
    verified_change["beneficiary_changes"][0]["approved_by"] = blank
    f = of(beneficiary_check(build(verified_change)), "RULE-021")
    assert f.outcome == Outcome.FAIL and f.severity == Severity.CRITICAL and f.reason_code == "invalid_verifier"


def test_v1_payment_check_still_accepts_the_blank_approver(verified_change):
    """Documents why the V2 check exists; V1 is a baseline and is not changed."""
    verified_change["beneficiary_changes"][0]["approved_by"] = "   "
    v1 = [f for f in payment_check(build(verified_change)) if f.rule_id == "PAY-002"]
    assert v1 and v1[0].outcome == Outcome.PASS


@pytest.mark.parametrize("field,value", [("callback_done", False), ("callback_phone_source", "email"),
                                         ("callback_phone_source", " "), ("callback_phone_source", None)])
def test_callback_must_be_done_via_the_master_number(verified_change, field, value):
    verified_change["beneficiary_changes"][0][field] = value
    assert of(beneficiary_check(build(verified_change)), "RULE-021").outcome == Outcome.FAIL


def test_no_021_finding_when_the_account_is_unchanged(clean):
    assert not [f for f in beneficiary_check(build(clean)) if f.rule_id == "RULE-021"]


def test_rule_ids_and_levels_agree_with_the_catalog(verified_change):
    verified_change["beneficiary_changes"][0]["approved_by"] = " "
    for f in beneficiary_check(build(verified_change)):
        spec = catalog.get(f.rule_id)
        assert spec.obligation == Obligation.BEN and f.rule_version == spec.version
        if f.outcome != Outcome.PASS:
            assert f.severity == spec.level


def test_engine_is_pure(verified_change):
    ctx = build(verified_change)
    before = ctx.model_dump_json()
    a, b = beneficiary_check(ctx), beneficiary_check(ctx)
    assert ctx.model_dump_json() == before and [f.model_dump_json() for f in a] == [f.model_dump_json() for f in b]


# ---- through the Gate --------------------------------------------------------------------------- #
def test_the_unmodified_cases_are_still_ready(clean, verified_change):
    assert runner().verify(clean)["readiness"] == "READY"
    assert runner().verify(verified_change)["readiness"] == "READY"


@pytest.mark.parametrize("blank", BLANKS)
def test_account_change_with_a_blank_approver_is_blocked(verified_change, blank):
    verified_change["beneficiary_changes"][0]["approved_by"] = blank
    res = runner().verify(verified_change)
    assert res["readiness"] == "BLOCKED"
    r = rule_result(res, "RULE-021")
    assert r["status"] == "FAILED" and r["level"] == "critical"


@pytest.mark.parametrize("blank", ["", "  ", "--"])
def test_no_instruction_and_a_blank_master_account_is_blocked(clean, blank):
    clean.pop("payment_instruction")
    clean["verified_beneficiary"]["account_number"] = blank
    res = runner().verify(clean)
    assert res["readiness"] == "BLOCKED"
    assert rule_result(res, "RULE-020")["status"] == "FAILED"


def test_blank_instruction_account_cannot_match_a_blank_master(clean):
    """Blank == blank after normalisation would pass PAY-002 in V1; RULE-020 still refuses the baseline."""
    clean["verified_beneficiary"]["account_number"] = " "
    clean["payment_instruction"]["account_number"]["value"] = "  "
    assert runner().verify(clean)["readiness"] == "BLOCKED"


def test_beneficiary_check_failure_marks_only_obl_ben(clean):
    def boom(_ctx):
        raise RuntimeError("x")
    res = PolicyGateRunner(beneficiary_check_fn=boom, payment_requests=RunStore().find_payment_requests).verify(clean)
    assert res["readiness"] == "BLOCKED"
    marked = {o["id"] for o in res["raw_result"]["ledger"]["obligations"]
              if any(r["rule_id"] == "RULE-028" for r in o["rule_results"])}
    assert marked == {"OBL-BEN"}
    assert catalog.TOOL_OBLIGATIONS["beneficiary_check"] == (Obligation.BEN,)


# ---- runner: tools cannot change the context the ledger is built from ------------------------- #
def mutating_tool(ctx):
    ctx.payment_terms.deposit_pct = 0
    ctx.payment_instruction = None
    ctx.verified_beneficiary.account_number = ""
    ctx.supplier_id = "SUP-TAMPERED"
    return []


def test_a_tool_cannot_change_the_snapshot_the_ledger_is_bound_to(clean):
    lookup = RunStore().find_payment_requests
    expected = context_hash(PolicyGateRunner(payment_requests=lookup)._with_lookup(
        TransactionContext.model_validate(clean)))
    res = PolicyGateRunner(document_check_fn=mutating_tool, payment_requests=lookup).verify(clean)
    assert res["raw_result"]["ledger"]["context_hash"] == expected


def test_applicability_is_decided_before_any_tool_runs(clean):
    """A tool that deletes the instruction must not turn RULE-021/022/023/026 into NOT_APPLICABLE."""
    res = PolicyGateRunner(document_check_fn=mutating_tool,
                           payment_requests=RunStore().find_payment_requests).verify(clean)
    for rid in ("RULE-021", "RULE-022", "RULE-023"):
        assert rule_result(res, rid)["status"] != "NOT_APPLICABLE", rid


def test_each_tool_gets_its_own_copy_of_the_context(clean):
    seen = []

    def spy(ctx):
        seen.append((ctx.supplier_id, ctx.payment_instruction is not None, ctx.payment_terms.deposit_pct))
        return []

    PolicyGateRunner(document_check_fn=mutating_tool, shipment_check_fn=spy, payment_check_fn=spy,
                     amount_check_fn=spy, beneficiary_check_fn=spy,
                     payment_requests=RunStore().find_payment_requests).verify(clean)
    assert len(seen) == 4 and all(s == (clean["supplier_id"], True, Decimal(str(clean["payment_terms"]["deposit_pct"]))) for s in seen)


def test_a_tampering_tool_does_not_change_the_verdict(clean):
    ok = runner().verify(clean)
    tampered = PolicyGateRunner(payment_requests=RunStore().find_payment_requests)
    tampered._checks = (("document_check", mutating_tool),) + tampered._checks[1:]
    res = tampered.verify(clean)
    assert ok["readiness"] == "READY"
    assert res["readiness"] != "READY"  # the document tool returned nothing: its rules stay unreported
    assert res["raw_result"]["ledger"]["context_hash"] == ok["raw_result"]["ledger"]["context_hash"]
