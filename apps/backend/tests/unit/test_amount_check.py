"""S4-04: Payment Request, Payment History and amount_check (RULE-035 / 024 / 025 / 036).

Pure engine tests first, then the store lookup and the BUG-02 / BUG-06 end-to-end cases through
the PolicyGateRunner. Findings use v2 rule ids (these rules have no V1 code).
"""

import copy
from decimal import Decimal

import pytest

from conftest import build
from app.engines.payment_risk.amount_check import amount_check
from app.policies import catalog
from app.policies.catalog import Obligation
from app.policies.runner import PolicyGateRunner
from app.repositories.store import RunStore
from app.schemas.transaction import (Outcome, PaymentHistory, PaymentRequest, Severity, TransactionContext)

PR = {"id": "PR-001", "supplier_id": "SUP-VN-ANPHU", "invoice_ref": "INV-APG-2611", "amount": "13195.00",
      "currency": "USD", "due_basis": "against_copy_bl", "beneficiary_ref": "server-side", "created_by": "server-side"}
HIST = {"invoice_ref": "INV-APG-2611", "paid_items": [], "confirmed_none_paid": True,
        "source": "AP ledger export", "confirmed_by": "ap.lead@harbourline.hk"}


def make(raw, pr=PR, hist=HIST, others=(), **extra):
    d = copy.deepcopy(raw)
    if pr is not None:
        d["payment_request"] = {**pr, **extra.pop("pr_over", {})}
    if hist is not None:
        d["payment_history"] = {**hist, **extra.pop("hist_over", {})}
    if others is not None:
        d["other_payment_requests"] = list(others)
    d.update(extra)
    return d


def run(raw, **kw):
    return amount_check(build(make(raw, **kw)))


def of(findings, rule_id, subject="payment_request"):
    """The one finding of a rule (for RULE-025 with a PI there are two: pick the request's by default)."""
    got = [f for f in findings if f.rule_id == rule_id]
    if len(got) > 1:
        got = [f for f in got if f.subject == subject]
    assert len(got) == 1, [f.rule_id for f in findings]
    return got[0]


# ---- schemas -------------------------------------------------------------------------------- #
def test_new_context_fields_default_to_none_not_zero(raw):
    ctx = build(raw)
    assert ctx.payment_request is None and ctx.payment_history is None and ctx.other_payment_requests is None


def test_amounts_are_decimal_strings():
    pr = PaymentRequest.model_validate(PR)
    assert pr.amount == Decimal("13195.00") and isinstance(pr.amount, Decimal)
    h = PaymentHistory.model_validate({**HIST, "paid_items": [{"kind": "payment", "amount": "100.10", "currency": "USD"}]})
    assert h.paid_items[0].amount == Decimal("100.10")


# ---- all good ------------------------------------------------------------------------------- #
def test_clean_request_passes_every_amount_rule(raw):
    fs = run(raw)
    assert {f.rule_id for f in fs} == {"RULE-035", "RULE-024", "RULE-025", "RULE-036"}
    assert all(f.outcome == Outcome.PASS for f in fs), [(f.rule_id, f.message) for f in fs]


def test_engine_is_pure_and_deterministic(raw):
    ctx = build(make(raw))
    before = ctx.model_dump_json()
    a, b = amount_check(ctx), amount_check(ctx)
    assert ctx.model_dump_json() == before
    assert [f.model_dump_json() for f in a] == [f.model_dump_json() for f in b]


def test_rule_ids_and_levels_agree_with_the_catalog(raw):
    fs = run(raw, pr_over={"amount": "1.00"}, hist=None)
    for f in fs:
        spec = catalog.get(f.rule_id)
        assert spec.obligation in (Obligation.PR, Obligation.AMT)
        assert f.rule_version == spec.version
        if f.outcome != Outcome.PASS:
            assert f.severity == spec.level, f.rule_id


# ---- RULE-035 ------------------------------------------------------------------------------- #
def test_missing_payment_request_abstains_critical_everywhere(raw):
    fs = run(raw, pr=None)
    for rid in ("RULE-035", "RULE-024", "RULE-025"):
        f = of(fs, rid)
        assert f.outcome == Outcome.ABSTAIN and f.reason_code == "missing_payment_request", rid
    assert of(fs, "RULE-035").severity == Severity.CRITICAL


@pytest.mark.parametrize("field,blank", [(f, b) for f in ("id", "supplier_id", "invoice_ref", "currency",
                                                          "due_basis", "beneficiary_ref")
                                         for b in (None, "", "  ")] + [("amount", None)])
def test_incomplete_payment_request_fails_035(raw, field, blank):
    f = of(run(raw, pr_over={field: blank}), "RULE-035")
    assert f.outcome == Outcome.FAIL and f.severity == Severity.CRITICAL
    assert field in f.message


@pytest.mark.parametrize("amount", ["0", "-5.00"])
def test_non_positive_amount_fails_035(raw, amount):
    assert of(run(raw, pr_over={"amount": amount}), "RULE-035").outcome == Outcome.FAIL


def test_invoice_ref_must_match_the_invoice_but_not_its_formatting(raw):
    assert of(run(raw, pr_over={"invoice_ref": "inv apg 2611"}), "RULE-035").outcome == Outcome.PASS
    f = of(run(raw, pr_over={"invoice_ref": "INV-OTHER-1"}), "RULE-035")
    assert f.outcome == Outcome.FAIL and "invoice" in f.message.lower()


def test_supplier_must_match_the_transaction(raw):
    assert of(run(raw, pr_over={"supplier_id": "SUP-OTHER"}), "RULE-035").outcome == Outcome.FAIL


# ---- RULE-036 ------------------------------------------------------------------------------- #
def test_no_payment_history_abstains_critical(raw):
    f = of(run(raw, hist=None), "RULE-036")
    assert f.outcome == Outcome.ABSTAIN and f.severity == Severity.CRITICAL
    assert f.reason_code == "missing_payment_history"


def test_confirmed_none_paid_is_a_valid_record(raw):
    assert of(run(raw), "RULE-036").outcome == Outcome.PASS


@pytest.mark.parametrize("why,over", [
    ("record for another invoice", {"invoice_ref": "INV-OTHER-9"}),
    ("neither confirmed nor listed", {"confirmed_none_paid": False, "paid_items": []}),
    ("no source", {"source": None}),
    ("no confirmer", {"confirmed_by": " "}),
    ("none paid yet items listed", {"paid_items": [{"kind": "payment", "amount": "1", "currency": "USD"}]}),
])
def test_unusable_history_record_abstains(raw, why, over):
    f = of(run(raw, hist_over=over), "RULE-036")
    assert f.outcome == Outcome.ABSTAIN and f.severity == Severity.CRITICAL, why


def test_duplicate_lookup_not_performed_abstains(raw):
    f = of(run(raw, others=None), "RULE-036")
    assert f.outcome == Outcome.ABSTAIN and f.reason_code == "lookup_not_performed"


def test_same_invoice_in_an_earlier_request_fails_whatever_the_transaction(raw):
    earlier = {**PR, "id": "PR-000", "invoice_ref": "inv apg/2611"}  # other id, other formatting
    f = of(run(raw, others=[earlier]), "RULE-036")
    assert f.outcome == Outcome.FAIL and f.severity == Severity.CRITICAL and f.reason_code == "duplicate_invoice"
    assert "PR-000" in f.message and "data" in f.message.lower()
    assert "fraud" not in f.message.lower()


def test_the_request_itself_is_not_its_own_duplicate(raw):
    assert of(run(raw, others=[PR]), "RULE-036").outcome == Outcome.PASS


def test_other_suppliers_and_invoices_are_not_duplicates(raw):
    others = [{**PR, "id": "PR-A", "supplier_id": "SUP-OTHER"}, {**PR, "id": "PR-B", "invoice_ref": "INV-OTHER-1"}]
    assert of(run(raw, others=others), "RULE-036").outcome == Outcome.PASS


def test_duplicate_wins_over_a_clean_history(raw):
    f = of(run(raw, others=[{**PR, "id": "PR-000"}], hist_over={"confirmed_none_paid": True}), "RULE-036")
    assert f.outcome == Outcome.FAIL


# ---- RULE-025 / RULE-024 -------------------------------------------------------------------- #
# clean case: invoice 18,850.00 USD, 30% deposit -> balance 13,195.00
def paid(kind, amount, ccy="USD"):
    return {"kind": kind, "amount": amount, "currency": ccy, "paid_at": "2026-12-01T00:00:00"}


def test_amount_is_balance_due_after_deposit(raw):
    f = of(run(raw), "RULE-025")
    assert f.outcome == Outcome.PASS and f.subject == "payment_request"


def test_earlier_payments_reduce_the_amount_due(raw):
    h = {"confirmed_none_paid": False, "paid_items": [paid("payment", "5000.00")]}
    assert of(run(raw, hist_over=h, pr_over={"amount": "8195.00"}), "RULE-025").outcome == Outcome.PASS
    assert of(run(raw, hist_over=h), "RULE-025").outcome == Outcome.FAIL  # still asks for 13,195


def test_a_recorded_deposit_is_not_deducted_twice(raw):
    h = {"confirmed_none_paid": False, "paid_items": [paid("deposit", "5655.00")]}
    assert of(run(raw, hist_over=h), "RULE-025").outcome == Outcome.PASS


def test_wrong_amount_fails_critical(raw):
    f = of(run(raw, pr_over={"amount": "13195.50"}), "RULE-025")
    assert f.outcome == Outcome.FAIL and f.severity == Severity.CRITICAL
    assert Decimal(f.expected) == Decimal("13195.00") and Decimal(f.actual) == Decimal("13195.50")


def test_full_invoice_total_despite_deposit_is_flagged_as_double_deposit(raw):
    f = of(run(raw, pr_over={"amount": "18850.00"}), "RULE-025")
    assert f.outcome == Outcome.FAIL and "deposit" in f.message.lower()


def test_already_fully_paid_invoice_cannot_be_requested_again(raw):
    h = {"confirmed_none_paid": False, "paid_items": [paid("deposit", "5655.00"), paid("payment", "13195.00")]}
    assert of(run(raw, hist_over=h), "RULE-025").outcome == Outcome.FAIL


def test_amount_within_tolerance_passes(raw):
    assert of(run(raw, pr_over={"amount": "13195.01"}), "RULE-025").outcome == Outcome.PASS


def test_no_history_abstains_on_025(raw):
    f = of(run(raw, hist=None), "RULE-025")
    assert f.outcome == Outcome.ABSTAIN and f.severity == Severity.CRITICAL


def test_paid_item_in_another_currency_abstains(raw):
    h = {"confirmed_none_paid": False, "paid_items": [paid("payment", "100.00", "EUR")]}
    assert of(run(raw, hist_over=h), "RULE-025").outcome == Outcome.ABSTAIN


def test_request_currency_must_match_the_invoice(raw):
    fs = run(raw, pr_over={"currency": "EUR"})
    assert of(fs, "RULE-024").outcome == Outcome.FAIL and of(fs, "RULE-024").severity == Severity.MAJOR
    assert of(fs, "RULE-025").outcome == Outcome.ABSTAIN  # amounts in different currencies are not compared


def test_currency_compares_regardless_of_case(raw):
    assert of(run(raw, pr_over={"currency": "usd"}), "RULE-024").outcome == Outcome.PASS


def test_request_without_payment_instruction_is_checked_on_the_request(raw):
    raw = copy.deepcopy(raw)
    raw.pop("payment_instruction")
    fs = run(raw)
    assert all(f.outcome == Outcome.PASS for f in fs)


# ---- catalog: tool failure marks the right obligations ------------------------------------- #
def test_amount_check_failure_marks_pr_and_amt():
    assert catalog.TOOL_OBLIGATIONS["amount_check"] == (Obligation.PR, Obligation.AMT)
    covered = {o for obls in catalog.TOOL_OBLIGATIONS.values() for o in obls}
    assert covered == set(Obligation)


# ---- store: find_payment_requests ------------------------------------------------------------ #
def _pr(**over):
    return PaymentRequest.model_validate({**PR, **over})


def test_store_finds_by_supplier_and_normalised_invoice_ref():
    s = RunStore()
    s.save_payment_request("t1", _pr(id="PR-1", invoice_ref="INV-APG-2611"), transaction_id="TX-1")
    s.save_payment_request("t1", _pr(id="PR-2", invoice_ref="INV-OTHER"), transaction_id="TX-2")
    s.save_payment_request("t1", _pr(id="PR-3", supplier_id="SUP-X"), transaction_id="TX-3")
    s.save_payment_request("t2", _pr(id="PR-4"), transaction_id="TX-4")  # other tenant
    got = s.find_payment_requests("t1", "SUP-VN-ANPHU", "INVAPG2611")
    assert [p.id for p in got] == ["PR-1"] and isinstance(got[0], PaymentRequest)


def test_store_save_is_idempotent_per_id():
    s = RunStore()
    for _ in range(2):
        s.save_payment_request("t1", _pr(id="PR-1"), transaction_id="TX-1")
    assert len(s.find_payment_requests("t1", "SUP-VN-ANPHU", "INVAPG2611")) == 1


# ---- end to end through the Gate ------------------------------------------------------------- #
def runner_for(store=None):
    return PolicyGateRunner(payment_requests=store.find_payment_requests if store else None)


def test_clean_case_with_request_and_history_is_ready(raw):
    res = runner_for(RunStore()).verify(make(raw))
    assert res["readiness"] == "READY", res["raw_result"]["gate"]
    assert res["complete"] is True


def test_bug02_no_instruction_and_no_amount_requested_is_not_ready(raw):
    d = copy.deepcopy(raw)
    d.pop("payment_instruction")
    res = runner_for(RunStore()).verify(d)
    assert res["readiness"] != "READY"
    assert res["readiness"] == "BLOCKED"  # RULE-035 / 025 abstain at Critical


def test_bug06_same_invoice_new_transaction_is_detected(raw):
    store = RunStore()
    first = make(raw)
    assert runner_for(store).verify(first)["readiness"] == "READY"
    store.save_payment_request(first["tenant_id"], PaymentRequest.model_validate(PR), transaction_id=first["transaction_id"])
    # the first request, re-run, is not its own duplicate
    assert runner_for(store).verify(first)["readiness"] == "READY"

    second = make(raw, pr_over={"id": "PR-002", "invoice_ref": "inv apg 2611"})
    second["transaction_id"] = "TX-2026-0099"
    res = runner_for(store).verify(second)
    assert res["readiness"] == "BLOCKED"
    assert any(f["rule_id"] == "RULE-036" and f["outcome"] == "fail" for f in res["findings"])


def test_without_a_lookup_the_duplicate_check_cannot_pass(raw):
    res = PolicyGateRunner().verify(make(raw))
    assert res["readiness"] == "BLOCKED"
    assert any(f["rule_id"] == "RULE-036" and f["reason_code"] == "lookup_not_performed" for f in res["findings"])


def test_client_cannot_hide_duplicates_by_sending_an_empty_list(raw):
    store = RunStore()
    store.save_payment_request("t-harbourline", PaymentRequest.model_validate({**PR, "id": "PR-000"}),
                               transaction_id="TX-OLD")
    res = runner_for(store).verify(make(raw, others=[]))
    assert res["readiness"] == "BLOCKED"


def test_client_list_is_ignored_even_without_a_lookup(raw):
    res = PolicyGateRunner().verify(make(raw, others=[]))
    assert res["readiness"] != "READY"


def test_amount_check_crash_is_blocked_and_marks_pr_and_amt(raw):
    def boom(_ctx):
        raise RuntimeError("x")
    res = PolicyGateRunner(amount_check_fn=boom, payment_requests=RunStore().find_payment_requests).verify(make(raw))
    assert res["readiness"] == "BLOCKED"
    marked = {o["id"] for o in res["raw_result"]["ledger"]["obligations"]
              if any(r["rule_id"] == "RULE-028" for r in o["rule_results"])}
    assert marked == {"OBL-PR", "OBL-AMT"}


# =============================================================================================== #
# Review round 2
# =============================================================================================== #
from app.engines.payment_risk.amount_check import amount_due, resolve_supplier  # noqa: E402
from app.engines.payment_risk.payment_check import payment_check  # noqa: E402


def payload(raw, **kw):
    """make() then let the caller edit the dict."""
    return make(raw, **kw)


# ---- A: the amount due is computed once, by amount_check ------------------------------------- #
# clean case: PI amount 13,195.00 = PR amount = balance due after the 30% deposit
PARTIAL = {"confirmed_none_paid": False, "paid_items": [paid("payment", "5000.00")]}  # due is now 8,195.00


def set_pi_amount(d, amount):
    d["payment_instruction"]["amount"]["value"] = amount
    return d


def v2(d, store=None):
    return runner_for(store or RunStore()).verify(d)


def rule25(res):
    return [f for f in res["findings"] if f["rule_id"] == "RULE-025"]


def test_A1_no_instruction_amount_is_judged_on_the_request_only(raw):
    d = payload(raw)
    d.pop("payment_instruction")
    res = v2(d)
    assert res["readiness"] == "READY"
    assert [f["subject"] for f in rule25(res)] == ["payment_request"]


def test_A2_instruction_equal_to_request_and_due_is_ready(raw):
    res = v2(payload(raw))
    assert res["readiness"] == "READY"
    assert sorted(f["subject"] for f in rule25(res)) == ["payment_instruction", "payment_request"]
    assert all(f["outcome"] == "pass" for f in rule25(res))


def test_A3_earlier_payment_makes_v1_pay_006_wrong_but_v2_passes(raw):
    """V1 PAY-006 ignores the payment history, so it would fail a request that correctly asks for 8,195.
    On the V2 path only amount_check decides the amount; payment_check.py itself is unchanged."""
    d = set_pi_amount(payload(raw, hist_over=PARTIAL, pr_over={"amount": "8195.00"}), "8195.00")
    v1 = payment_check(build(d))
    assert any(f.rule_id == "PAY-006" and f.outcome == Outcome.FAIL for f in v1), "V1 baseline must stay as it was"
    res = v2(d)
    assert res["readiness"] == "READY", res["raw_result"]["gate"]
    assert not any(f["rule_id"] == "PAY-006" for f in res["findings"])
    assert any(f["rule_id"] == "PAY-006" for f in res["raw_result"]["superseded_findings"])


def test_A4_instruction_differing_from_the_request_is_blocked(raw):
    d = set_pi_amount(payload(raw), "13195.50")  # PR and due are 13,195.00
    res = v2(d)
    assert res["readiness"] == "BLOCKED"
    pi = next(f for f in rule25(res) if f["subject"] == "payment_instruction")
    assert pi["outcome"] == "fail" and pi["severity"] == "critical" and "request" in pi["message"].lower()


def test_A5_request_and_instruction_agree_but_not_with_the_amount_due_is_blocked(raw):
    d = set_pi_amount(payload(raw, pr_over={"amount": "18850.00"}), "18850.00")  # both ignore the deposit
    res = v2(d)
    assert res["readiness"] == "BLOCKED"
    assert {f["subject"] for f in rule25(res) if f["outcome"] == "fail"} == {"payment_request", "payment_instruction"}


def test_A6_request_matches_due_but_instruction_asks_for_the_total_is_blocked(raw):
    res = v2(set_pi_amount(payload(raw), "18850.00"))
    assert res["readiness"] == "BLOCKED"
    pi = next(f for f in rule25(res) if f["subject"] == "payment_instruction")
    assert pi["outcome"] == "fail" and "deposit" in pi["message"].lower()


def test_A7_instruction_amount_unreadable_abstains(raw):
    d = payload(raw)
    d["payment_instruction"]["amount"] = {"value": None}
    res = v2(d)
    assert res["readiness"] == "BLOCKED"
    assert any(f["subject"] == "payment_instruction" and f["outcome"] == "abstain" for f in rule25(res))


def test_A8_due_is_computed_once_and_shared(raw):
    ctx = build(payload(raw, hist_over=PARTIAL, pr_over={"amount": "8195.00"}))
    due = amount_due(ctx)
    assert due.value == Decimal("8195.00") and due.problem is None
    exp = {f.subject: Decimal(f.expected) for f in amount_check(ctx) if f.rule_id == "RULE-025" and f.expected}
    assert set(exp.values()) <= {due.value}


def test_A9_pay_006_is_only_dropped_from_payment_check_on_the_v2_path(raw):
    ctx = build(payload(raw))
    assert any(f.rule_id == "PAY-006" for f in payment_check(ctx))  # V1 tool still emits it
    res = v2(payload(raw))
    assert not any(f["rule_id"] == "PAY-006" for f in res["findings"])
    assert any(f["rule_id"] == "PAY-005" for f in res["findings"]), "only PAY-006 is superseded"


# ---- B: implausible deposit / history data must never reach READY ----------------------------- #
@pytest.mark.parametrize("pct", ["-30", "-0.01", "100.01", "150"])
def test_B1_deposit_pct_outside_0_100_is_not_computed(raw, pct):
    d = payload(raw)
    d["payment_terms"]["deposit_pct"] = pct
    res = v2(d)
    assert res["readiness"] == "BLOCKED"
    f = next(f for f in rule25(res) if f["subject"] == "payment_request")
    assert f["outcome"] == "abstain" and f["reason_code"] == "invalid_deposit_pct"


@pytest.mark.parametrize("pct", ["0", "100"])
def test_B2_deposit_pct_bounds_are_valid(raw, pct):
    d = payload(raw)
    d["payment_terms"]["deposit_pct"] = pct
    ctx = build(d)
    assert amount_due(ctx).problem is None


@pytest.mark.parametrize("kind", ["payment", "deposit"])
@pytest.mark.parametrize("amount", ["-5000.00", "0", "0.00"])
def test_B3_non_positive_paid_item_is_rejected(raw, kind, amount):
    """A negative "payment" (refund / credit note) would raise the amount due; not supported -> reject."""
    h = {"confirmed_none_paid": False, "paid_items": [paid(kind, amount)]}
    res = v2(payload(raw, hist_over=h, pr_over={"amount": "18195.00"}))
    assert res["readiness"] == "BLOCKED"
    f36 = next(f for f in res["findings"] if f["rule_id"] == "RULE-036")
    assert f36["outcome"] == "abstain" and f36["reason_code"] == "invalid_history"
    assert next(f for f in rule25(res) if f["subject"] == "payment_request")["outcome"] == "abstain"


def test_B4_the_refund_attack_does_not_pass_025(raw):
    h = {"confirmed_none_paid": False, "paid_items": [paid("payment", "-5000.00")]}
    f = of(run(raw, hist_over=h, pr_over={"amount": "18195.00"}), "RULE-025")
    assert f.outcome != Outcome.PASS


def test_B5_deposit_items_must_add_up_to_the_deposit_in_the_terms(raw):
    ok = {"confirmed_none_paid": False, "paid_items": [paid("deposit", "3000.00"), paid("deposit", "2655.00")]}
    fs = run(raw, hist_over=ok)
    assert of(fs, "RULE-036").outcome == Outcome.PASS and of(fs, "RULE-025").outcome == Outcome.PASS
    bad = {"confirmed_none_paid": False, "paid_items": [paid("deposit", "1000.00")]}
    f = of(run(raw, hist_over=bad), "RULE-036")
    assert f.outcome == Outcome.ABSTAIN and f.severity == Severity.CRITICAL and f.reason_code == "conflicting_history"


def test_B6_deposit_item_when_terms_have_no_deposit_is_a_conflict(raw):
    d = payload(raw, hist_over={"confirmed_none_paid": False, "paid_items": [paid("deposit", "100.00")]})
    d["payment_terms"]["deposit_pct"] = "0"
    f = of(amount_check(build(d)), "RULE-036")
    assert f.outcome == Outcome.ABSTAIN and f.reason_code == "conflicting_history"


def test_B7_no_deposit_item_with_a_deposit_in_the_terms_is_allowed(raw):
    assert of(run(raw), "RULE-036").outcome == Outcome.PASS  # HIST lists nothing, terms have 30%


# ---- C: supplier must be determined from the context and agree everywhere --------------------- #
def drop(d, *paths):
    for path in paths:
        obj = d
        for key in path[:-1]:
            obj = obj[key]
        obj[path[-1]] = "" if path[0] == "verified_beneficiary" else None  # its supplier_id is a required str
    return d


SOURCES = {"transaction": ("supplier_id",), "po": ("po", "supplier_id"), "beneficiary": ("verified_beneficiary", "supplier_id")}


@pytest.mark.parametrize("drop_which", [["transaction"], ["po"], ["beneficiary"], ["transaction", "po"],
                                        ["transaction", "beneficiary"], ["po", "beneficiary"]])
def test_C1_one_trusted_source_is_enough(raw, drop_which):
    d = drop(payload(raw), *[SOURCES[w] for w in drop_which])
    r = resolve_supplier(build(d))
    assert r.supplier == "SUP-VN-ANPHU" and r.problem is None


def test_C2_no_trusted_source_abstains_critical(raw):
    d = drop(payload(raw), *SOURCES.values())
    f = of(amount_check(build(d)), "RULE-035")
    assert f.outcome == Outcome.ABSTAIN and f.severity == Severity.CRITICAL and f.reason_code == "supplier_unresolved"
    assert of(amount_check(build(d)), "RULE-036").outcome == Outcome.ABSTAIN


@pytest.mark.parametrize("source", list(SOURCES))
def test_C3_any_disagreement_is_rejected(raw, source):
    d = payload(raw)
    obj = d
    for key in SOURCES[source][:-1]:
        obj = obj[key]
    obj[SOURCES[source][-1]] = "SUP-IMPOSTOR"
    f = of(amount_check(build(d)), "RULE-035")
    assert f.outcome == Outcome.FAIL and f.severity == Severity.CRITICAL and f.reason_code == "supplier_conflict"
    assert "SUP-IMPOSTOR" in f.message


def test_C4_request_naming_another_supplier_is_rejected(raw):
    f = of(run(raw, pr_over={"supplier_id": "SUP-IMPOSTOR"}), "RULE-035")
    assert f.outcome == Outcome.FAIL and f.reason_code == "supplier_conflict"


def test_C5_supplier_comparison_ignores_case_and_separators(raw):
    assert of(run(raw, pr_over={"supplier_id": "sup vn-anphu"}), "RULE-035").outcome == Outcome.PASS


def test_C6_duplicate_is_found_when_the_transaction_has_no_supplier_id(raw):
    store = RunStore()
    store.save_payment_request("t-harbourline", PaymentRequest.model_validate({**PR, "id": "PR-000"}),
                               transaction_id="TX-OLD")
    d = drop(payload(raw), SOURCES["transaction"])
    res = v2(d, store)
    assert res["readiness"] == "BLOCKED"
    assert any(f["rule_id"] == "RULE-036" and f["reason_code"] == "duplicate_invoice" for f in res["findings"])


def test_C7_no_lookup_is_made_when_the_supplier_is_unresolved(raw):
    calls = []
    d = drop(payload(raw), *SOURCES.values())
    runner = PolicyGateRunner(payment_requests=lambda *a: calls.append(a) or [])
    res = runner.verify(d)
    assert not calls and res["readiness"] == "BLOCKED"


def test_C8_the_lookup_uses_the_trusted_supplier_not_the_one_on_the_request(raw):
    calls = []
    runner = PolicyGateRunner(payment_requests=lambda *a: calls.append(a) or [])
    runner.verify(payload(raw, pr_over={"supplier_id": "SUP-IMPOSTOR"}))
    assert not calls, "a conflicting supplier must not be used for the duplicate lookup"
