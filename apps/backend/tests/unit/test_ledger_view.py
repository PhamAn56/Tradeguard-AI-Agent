"""S4-A: the masked ledger sample for cases 2, 3, 4 (snapshot, obligation, status, code, source, allowed actions)."""

import json

import pytest

from app.policies import catalog
from app.policies.catalog import Obligation
from app.policies.ledger import Ledger, ObligationStatus
from app.policies.ledger_view import (
    FIX, RERUN, RUN_CHECK, VERIFY, WAIVE, allowed_actions, ledger_from_state, ledger_sample, not_applicable_because,
    six_obligation_problems,
)
from app.policies.runner import PolicyGateRunner
from app.policies.sample_runs import load_case, v2_run
from app.schemas.transaction import TransactionContext

ST = ObligationStatus


@pytest.fixture(scope="module")
def samples():
    out = {}
    for name in ("case1", "case2", "case3", "case4"):
        payload = load_case(name)
        state, _store = v2_run(payload)
        led = ledger_from_state(state)
        out[name] = (state, led, ledger_sample(led, TransactionContext.model_validate(payload),
                                               gate=state["policy_gate"]["gate"], label=name), payload)
    return out


def rule(sample, rule_id):
    return next(r for o in sample["obligations"] for r in o["rules"] if r["rule_id"] == rule_id)


def obl(sample, obl_id):
    return next(o for o in sample["obligations"] if o["id"] == obl_id)


# ---- the sample says what was asked ------------------------------------------------------------ #
def test_every_sample_has_the_six_obligations_with_all_their_catalog_rules(samples):
    for name, (_s, led, sample, _p) in samples.items():
        assert six_obligation_problems(led) == [], name
        assert sample["six_obligations_ok"] is True
        assert [o["id"] for o in sample["obligations"]] == [o.value for o in Obligation]
        for o in sample["obligations"]:
            assert {r["rule_id"] for r in o["rules"]} >= {s.rule_id for s in catalog.rules_for(Obligation(o["id"]))}


def test_sample_carries_snapshot_obligation_status_code_source_and_allowed_actions(samples):
    sample = samples["case2"][2]
    assert sample["snapshot"]["context_hash"] and len(sample["snapshot"]["context_hash"]) == 12
    assert sample["snapshot"]["catalog_version"] == catalog.CATALOG_VERSION
    r = rule(sample, "RULE-008")
    assert r["v1_code"] == "DOC-023" and r["status"] == "FAILED" and r["level"] == "major"
    assert r["open_subjects"] == ["inv line 2 (PL-220)"]
    assert r["evidence"] and {"doc_id", "doc_version", "page", "field"} <= set(r["evidence"][0])
    assert r["allowed_actions"] == [FIX]  # RULE-008 closes only by fixing the document (closure S)
    assert obl(sample, "OBL-COM")["status"] == "FAILED"


def test_case2_gate_is_blocked_by_the_critical_rule_not_by_the_price_rule(samples):
    sample = samples["case2"][2]
    assert sample["gate"]["readiness"] == "BLOCKED" and sample["gate"]["step"] == 2
    assert sample["gate"]["reasons"] == ["OBL-COM/RULE-011 FAILED"]
    assert rule(sample, "RULE-011")["level"] == "critical"


def test_case3_shows_rule_021_023_026_under_obl_ben_because_they_were_found(samples):
    sample = samples["case3"][2]
    ben = obl(sample, "OBL-BEN")
    assert ben["status"] == "FAILED"
    open_ids = {r["rule_id"] for r in ben["rules"] if r["status"] == "FAILED"}
    assert open_ids == {"RULE-021", "RULE-023", "RULE-026"}
    codes = {r["rule_id"]: r["v1_code"] for r in ben["rules"]}
    assert (codes["RULE-021"], codes["RULE-023"], codes["RULE-026"]) == ("PAY-002", "PAY-004", "PAY-007")
    assert all(rule(sample, rid)["level"] == "critical" for rid in open_ids)
    assert sample["gate"]["readiness"] == "BLOCKED"
    assert sorted(sample["gate"]["reasons"]) == ["OBL-BEN/RULE-021 FAILED", "OBL-BEN/RULE-023 FAILED",
                                                 "OBL-BEN/RULE-026 FAILED"]


def test_the_relation_is_not_invented_when_the_findings_are_absent(samples):
    for name in ("case1", "case2", "case4"):
        ben = obl(samples[name][2], "OBL-BEN")
        assert ben["status"] == "PASSED", name
        assert not [r for r in ben["rules"] if r["status"] != "PASSED"], name


def test_case3_allowed_actions_follow_the_catalog_and_never_include_a_waiver(samples):
    sample = samples["case3"][2]
    assert rule(sample, "RULE-021")["allowed_actions"] == [FIX]
    assert rule(sample, "RULE-023")["allowed_actions"] == [FIX]
    assert rule(sample, "RULE-026")["allowed_actions"] == [VERIFY]  # sender domain: authorised verification
    for o in sample["obligations"]:
        for r in o["rules"]:
            if r["level"] == "critical":
                assert WAIVE not in r["allowed_actions"], r["rule_id"]


def test_case4_pending_rules_wait_for_the_harness_and_the_missing_document_is_a_fix(samples):
    sample = samples["case4"][2]
    assert sample["gate"]["readiness"] == "NOT_ASSESSED" and sample["gate"]["step"] == 3
    for rid in ("RULE-012", "RULE-013", "RULE-015", "RULE-019"):
        r = rule(sample, rid)
        assert r["status"] == "PENDING" and r["allowed_actions"] == [RUN_CHECK]
    miss = rule(sample, "RULE-018")
    assert miss["status"] == "FAILED" and miss["open_subjects"] == ["BILL_OF_LADING"] and miss["allowed_actions"] == [FIX]
    assert obl(sample, "OBL-SHP")["complete"] is False


# ---- allowed actions in each state ------------------------------------------------------------- #
def _result(rule_id, status, level):
    from app.policies.ledger import RuleResult
    return RuleResult(rule_id=rule_id, status=status, level=level)


def test_actions_by_state():
    from app.schemas.transaction import Severity as Sev
    assert allowed_actions(_result("RULE-013", ST.PASSED, Sev.MAJOR)) == []
    assert allowed_actions(_result("RULE-013", ST.FAILED, Sev.MAJOR)) == [FIX, WAIVE]  # S, W: waivable below Critical
    assert allowed_actions(_result("RULE-013", ST.FAILED, Sev.CRITICAL)) == [FIX]  # never waived at Critical
    assert allowed_actions(_result("RULE-013", ST.STALE, Sev.MAJOR)) == [RERUN]  # only a new run on this snapshot
    assert allowed_actions(_result("RULE-013", ST.ABSTAIN, Sev.MAJOR)) == [FIX, WAIVE]
    assert allowed_actions(_result("RULE-015", ST.FAILED, Sev.MAJOR)) == [FIX, VERIFY, WAIVE]


def test_not_applicable_rule_has_no_action_and_a_reason():
    payload = load_case("case3")
    payload.pop("payment_instruction")
    ctx = TransactionContext.model_validate(payload)
    res = PolicyGateRunner().verify(payload)
    led = Ledger.model_validate(res["raw_result"]["ledger"])
    sample = ledger_sample(led, ctx)
    for rid in ("RULE-021", "RULE-022", "RULE-023", "RULE-026"):
        r = rule(sample, rid)
        assert r["applicable"] is False and r["status"] == "NOT_APPLICABLE" and r["allowed_actions"] == []
        assert r["not_applicable_because"] and "payment_instruction_present" in r["not_applicable_because"][0]
    assert not_applicable_because(ctx, "RULE-001") == []  # a mandatory rule is never NA


# ---- nothing sensitive leaves ------------------------------------------------------------------- #
def test_sample_hides_money_accounts_names_messages_and_snippets(samples):
    for name, (_s, led, sample, payload) in samples.items():
        text = json.dumps(sample)
        ctx = TransactionContext.model_validate(payload)
        pi = ctx.payment_instruction
        secrets = [ctx.tenant_id, ctx.supplier_id or "", ctx.invoice.total.value and str(ctx.invoice.total.value)]
        if pi is not None:
            secrets += [pi.account_number.value or "", pi.beneficiary_name.value or "", pi.swift.value or "",
                        pi.sender_email or ""]
        vb = ctx.verified_beneficiary
        if vb is not None:
            secrets += [vb.account_number, vb.beneficiary_name]
        for secret in filter(None, secrets):
            assert str(secret) not in text, (name, secret)
        for key in ('"message"', '"snippet"', '"expected"', '"actual"', '"messages"'):
            assert key not in text, (name, key)
        for _o, r in led.results():  # no free text from the findings either
            for m in r.messages:
                assert m not in text


def test_payment_request_ids_are_masked_so_samples_are_stable(samples):
    text = json.dumps(samples["case3"][2])
    assert "payment_request:PR-***" in text and "PR-4" not in text


def test_ledger_from_state_refuses_a_missing_or_malformed_record():
    assert ledger_from_state({}) is None
    assert ledger_from_state({"policy_gate": {"rules": {}}}) is None
    assert ledger_from_state({"policy_gate": {"rules": {"OBL-PR": [{"nonsense": 1}]}}}) is None
