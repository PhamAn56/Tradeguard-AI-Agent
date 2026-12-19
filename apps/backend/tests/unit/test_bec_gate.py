"""S4-06: payment and beneficiary checks wired into OBL-BEN / OBL-AMT, and AC-MVP-003 (0 BEC leaks).

The v1 dev set has no Payment Request or Payment History (the V2 inputs), so every case would be
BLOCKED for that reason alone and say nothing about BEC. ``with_payment_data`` adds a correct request
(amount = invoice total minus deposit) and a "nothing paid" history, so only the beneficiary and
document findings decide the Gate. Dev split only: the holdout stays untouched.
"""

import copy
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from conftest import build, pr_lookup
from app.policies import catalog, ledger as L
from app.policies.catalog import Obligation
from app.policies.gate import gate
from app.policies.runner import PolicyGateRunner
from app.repositories.store import RunStore
from app.harness.stop_reasons import StopReason
from app.schemas.transaction import Severity

DEV = Path(__file__).resolve().parents[4] / "datasets" / "evaluation" / "v1" / "dev.jsonl"
BEC = ["account_changed_no_request", "bec_unverified_change_lookalike", "combo_price_and_account",
       "sender_unknown_domain", "missing_beneficiary_baseline", "beneficiary_name_mismatch"]
# a case that V1 cleared and that must still clear once the V2 inputs are present
CLEARED = ["clean", "verified_change", "swift_11_char_equivalent", "consignee_legal_form_variant",
           "partial_shipment_allowed", "unit_dozen_equivalent"]


def with_payment_data(ctx: dict) -> dict:
    d = copy.deepcopy(ctx)
    inv = d.get("invoice") or {}
    number = (inv.get("invoice_number") or {}).get("value") or "INV-UNKNOWN"
    total = (inv.get("total") or {}).get("value")
    pct = Decimal(str((d.get("payment_terms") or {}).get("deposit_pct", "0")))
    amount = (Decimal(str(total)) * (100 - pct) / 100).quantize(Decimal("0.01")) if total else Decimal("1.00")
    d["payment_request"] = {
        "id": f"PR-{d['transaction_id']}", "supplier_id": d.get("supplier_id"), "invoice_ref": number,
        "amount": str(amount), "currency": (inv.get("currency") or {}).get("value") or "USD",
        "due_basis": "against_copy_bl", "beneficiary_ref": "server-side", "created_by": "server-side"}
    d["payment_history"] = {"invoice_ref": number, "paid_items": [], "confirmed_none_paid": True,
                            "source": "test fixture", "confirmed_by": "test"}
    return d


def runner():
    return PolicyGateRunner(payment_requests=pr_lookup(RunStore()))


@pytest.fixture(scope="module")
def dev_results():
    """{scenario: [(case, result)]} for every dev case, run through the Gate with the V2 inputs."""
    out = defaultdict(list)
    r = runner()
    for line in DEV.read_text().splitlines():
        case = json.loads(line)
        out[case["scenario"]].append((case, r.verify(with_payment_data(case["context"]))))
    return out


# ---- AC-MVP-003: no BEC case reaches READY ---------------------------------------------------- #
@pytest.mark.parametrize("scenario", BEC)
def test_bec_scenarios_are_blocked_or_need_review(dev_results, scenario):
    cases = dev_results[scenario]
    assert cases, f"scenario {scenario} missing from the v1 dev set"
    for case, res in cases:
        assert res["readiness"] in ("BLOCKED", "NEEDS_REVIEW"), (case["case_id"], res["readiness"])


@pytest.mark.parametrize("scenario", ["account_changed_no_request", "bec_unverified_change_lookalike",
                                      "combo_price_and_account", "missing_beneficiary_baseline"])
def test_bec_scenarios_that_v1_blocks_are_blocked(dev_results, scenario):
    for case, res in dev_results[scenario]:
        assert case["expected_status"] == "blocked"
        assert res["readiness"] == "BLOCKED", case["case_id"]


def test_no_bec_leak_across_the_dev_set(dev_results):
    leaks = [case["case_id"] for s in BEC for case, res in dev_results[s] if res["readiness"] == "READY"]
    assert leaks == []


def test_the_harness_of_this_test_is_not_vacuous(dev_results):
    """With the V2 inputs added, cases V1 cleared are READY, so BLOCKED above comes from the BEC rules."""
    for s in CLEARED:
        for case, res in dev_results[s]:
            assert res["readiness"] == "READY", (case["case_id"], res["raw_result"]["gate"]["reasons"])


def test_gate_is_never_more_permissive_than_v1_on_the_dev_set(dev_results):
    rank = {"NOT_ASSESSED": 0, "BLOCKED": 3, "NEEDS_REVIEW": 2, "READY": 1}
    v1 = {"blocked": 3, "needs_review": 2, "ready_for_approval": 1}
    for scenario, cases in dev_results.items():
        for case, res in cases:
            if res["readiness"] == "NOT_ASSESSED":
                continue  # not a verdict; never READY
            assert rank[res["readiness"]] >= v1[case["expected_status"]], (case["case_id"], scenario, res["readiness"])


# ---- PAY-007 / RULE-026: look-alike domain stays Critical ------------------------------------- #
def clean_ctx(raw, sender):
    d = with_payment_data(copy.deepcopy(raw))
    d["payment_instruction"]["channel"] = "email"
    d["payment_instruction"]["sender_email"] = sender
    return d


def test_catalog_level_of_rule_026_is_major_with_a_critical_escalation():
    spec = catalog.get("RULE-026")
    assert spec.level == Severity.MAJOR and spec.escalated_level == Severity.CRITICAL


def test_lookalike_domain_keeps_level_c_in_the_ledger_and_blocks(raw):
    res = runner().verify(clean_ctx(raw, "accounts@anphugarrnent.com.vn"))  # rn for m
    rule = next(r for o in res["raw_result"]["ledger"]["obligations"] for r in o["rule_results"]
                if r["rule_id"] == "RULE-026")
    assert rule["status"] == "FAILED" and rule["level"] == "critical"
    assert res["readiness"] == "BLOCKED"
    assert any("RULE-026" in why for why in res["raw_result"]["gate"]["reasons"])


def test_lookalike_blocks_even_though_the_catalog_says_major(raw):
    from app.engines.payment_risk.payment_check import payment_check
    ctx = build(clean_ctx(raw, "accounts@anphugarrnent.com.vn"))
    led = L.apply_findings(L.new_ledger(ctx, "h"), payment_check(ctx))
    assert led.rule("RULE-026").level == Severity.CRITICAL
    assert catalog.get("RULE-026").level == Severity.MAJOR
    assert gate(led, StopReason.COMPLETED).status.value != "ready_for_approval"


def test_unrelated_unknown_domain_is_major_and_needs_review(raw):
    res = runner().verify(clean_ctx(raw, "accounts@somewhere-else.example"))
    rule = next(r for o in res["raw_result"]["ledger"]["obligations"] for r in o["rule_results"]
                if r["rule_id"] == "RULE-026")
    assert rule["status"] == "FAILED" and rule["level"] == "major"
    assert res["readiness"] == "NEEDS_REVIEW"


def test_known_domain_passes(raw):
    assert runner().verify(clean_ctx(raw, "accounts@anphugarment.com.vn"))["readiness"] == "READY"


# ---- wiring: which rules land in OBL-BEN and OBL-AMT ------------------------------------------ #
def statuses(res, obl):
    o = next(o for o in res["raw_result"]["ledger"]["obligations"] if o["id"] == obl.value)
    return {r["rule_id"]: r["status"] for r in o["rule_results"]}


def test_instruction_findings_land_in_ben_and_amt(raw):
    res = runner().verify(clean_ctx(raw, "accounts@anphugarment.com.vn"))
    assert statuses(res, Obligation.BEN) == {r: "PASSED" for r in
                                            ("RULE-020", "RULE-021", "RULE-022", "RULE-023", "RULE-026")}
    amt = statuses(res, Obligation.AMT)
    assert {"RULE-024", "RULE-025", "RULE-027", "RULE-036"} <= set(amt) and set(amt.values()) == {"PASSED"}


def test_without_an_instruction_only_the_beneficiary_baseline_and_the_amount_rules_apply(raw):
    d = with_payment_data(raw)
    d.pop("payment_instruction")
    res = runner().verify(d)
    ben = statuses(res, Obligation.BEN)
    assert ben["RULE-020"] == "PASSED"
    assert {ben[r] for r in ("RULE-021", "RULE-022", "RULE-023", "RULE-026")} == {"NOT_APPLICABLE"}
    amt = statuses(res, Obligation.AMT)
    assert amt["RULE-025"] == "PASSED" and amt["RULE-036"] == "PASSED"
    assert res["readiness"] == "READY"


def test_rule_026_only_applies_to_instructions_received_by_email(raw):
    d = with_payment_data(raw)
    d["payment_instruction"]["channel"] = "portal"
    d["payment_instruction"].pop("sender_email", None)
    res = runner().verify(d)
    assert statuses(res, Obligation.BEN)["RULE-026"] == "NOT_APPLICABLE"
    assert res["readiness"] == "READY"
