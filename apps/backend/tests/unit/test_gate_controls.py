"""S4-B: control cases for BLOCKED vs the labels NEEDS_REVIEW / NOT_ASSESSED (IND-DEV-003 and IND-DEV-008).

The question: when a case is labelled NEEDS_REVIEW (low-quality scan) or NOT_ASSESSED (payment history unknown) but
the Gate says BLOCKED, is it (1) data missing outside the intent of the case, (2) a wrong applicability condition, or
(3) a wrong status priority? Each control changes ONE thing against a case that is READY, so the cause is the thing
that was changed and nothing else.

Findings these tests pin down (see docs/architecture/s4-policy-gate-handoff.md):

* A fully specified case is READY. Remove one group of data at a time and the Gate names exactly the rule that needs
  it; the blocking rules are the Critical ones (RULE-001, 020, 025, 035, 036).
* Scan quality of an amount (invoice total) and an unknown or unconfirmed payment history are BLOCKED by their own
  Critical rules (RULE-011 / RULE-025 / RULE-036 abstain). Only a non-amount field (a line quantity) gives
  NEEDS_REVIEW. The Gate does not lower a Critical ABSTAIN to a review (BRD 7: Critical beats PENDING).
* Several independent blockers: every one stays in the Gate reasons; removing one never hides another.
"""

import copy

import pytest

from conftest import build
from test_amount_check import HIST, PR, make
from app.evaluation.independent_dataset import RuntimeCaseInput
from app.evaluation.s4_ablation_runner import _build_runtime_state_with_store
from app.policies import catalog
from app.policies.catalog import PENDING_CONTROLLER_DOWNGRADES
from app.policies.runner import PolicyGateRunner
from app.schemas.transaction import Severity

NO_DUPLICATES = lambda tenant, supplier, ref: []  # noqa: E731 - "looked up: none found" (not "not looked up")


def gate(payload):
    res = PolicyGateRunner(payment_requests=NO_DUPLICATES).verify(payload)
    ledger = res["raw_result"]["ledger"]
    open_rules = {r["rule_id"]: (r["status"], r["level"]) for o in ledger["obligations"] for r in o["rule_results"]
                  if r["applicable"] and r["status"] not in ("PASSED", "WAIVED")}
    return res["readiness"], open_rules, res["raw_result"]["gate"]


def critical(open_rules):
    return {rid for rid, (_st, lvl) in open_rules.items() if lvl == "critical"}


# ---- A. single-field controls on a READY case (TransactionContext route) ----------------------- #
def test_control_case_is_ready(raw):
    readiness, open_rules, _ = gate(make(raw))
    assert (readiness, open_rules) == ("READY", {})


def quarantined(value=None):
    """How the extractor's grounding step leaves an ungrounded field (documents/extraction/grounding.py)."""
    return {"value": value, "confidence": 0.0, "grounded": False, "abstained": True}


def test_scan_quality_of_the_invoice_total_alone_is_blocked_by_critical_rules(raw):
    payload = make(raw)
    payload["invoice"]["total"] = quarantined()
    readiness, open_rules, verdict = gate(payload)
    assert readiness == "BLOCKED" and verdict["step"] == 2
    assert open_rules == {"RULE-010": ("ABSTAIN", "major"), "RULE-011": ("ABSTAIN", "critical"),
                          "RULE-025": ("ABSTAIN", "critical")}
    assert set(verdict["reasons"]) == {"OBL-COM/RULE-011 ABSTAIN", "OBL-AMT/RULE-025 ABSTAIN"}


def test_low_confidence_total_is_the_same_as_a_quarantined_one(raw):
    payload = make(raw)
    payload["invoice"]["total"] = {"value": payload["invoice"]["total"]["value"], "confidence": 0.2}
    readiness, open_rules, _ = gate(payload)
    assert readiness == "BLOCKED" and critical(open_rules) == {"RULE-011", "RULE-025"}


def test_scan_quality_of_a_line_quantity_alone_is_a_review_not_a_block(raw):
    payload = make(raw)
    payload["invoice"]["lines"][0]["qty"] = quarantined()
    readiness, open_rules, verdict = gate(payload)
    assert readiness == "NEEDS_REVIEW" and verdict["step"] == 4
    assert critical(open_rules) == set()
    assert {"RULE-009", "RULE-010"} <= set(open_rules)  # the rules that need that quantity abstain


@pytest.mark.parametrize("change", [
    pytest.param(dict(hist=None), id="history-unknown"),
    pytest.param(dict(hist_over={"confirmed_none_paid": False}), id="history-not-confirmed"),
    pytest.param(dict(hist_over={"source": None}), id="history-no-source"),
    pytest.param(dict(hist_over={"confirmed_by": None}), id="history-no-confirmer"),
])
def test_payment_history_confirmation_level_alone_is_blocked(raw, change):
    readiness, open_rules, verdict = gate(make(raw, **change))
    assert readiness == "BLOCKED" and verdict["step"] == 2
    assert open_rules == {"RULE-025": ("ABSTAIN", "critical"), "RULE-036": ("ABSTAIN", "critical")}


@pytest.mark.parametrize("hist", [
    pytest.param(HIST, id="confirmed-none-with-provenance"),
    pytest.param({**HIST, "confirmed_none_paid": False,
                  "paid_items": [{"kind": "payment", "amount": "0.01", "currency": "USD"}]}, id="recorded"),
])
def test_history_with_provenance_does_not_block(raw, hist):
    payload = make(raw, hist=hist)
    if hist["paid_items"]:  # a recorded earlier payment changes the amount due: the request must follow it
        payload["payment_request"]["amount"] = str(PR_AMOUNT - 0.01)
    readiness, open_rules, _ = gate(payload)
    assert readiness == "READY" and open_rules == {}, open_rules


PR_AMOUNT = float(PR["amount"])


def test_the_only_difference_between_control_and_variant_is_the_changed_field(raw):
    control, variant = make(raw), make(raw, hist=None)
    changed = {k for k in control if control[k] != variant.get(k)}
    assert changed == {"payment_history"}
    scan = copy.deepcopy(control)
    scan["invoice"]["total"] = quarantined()
    assert {k for k in control if control[k] != scan[k]} == {"invoice"}
    assert {k for k in control["invoice"] if control["invoice"][k] != scan["invoice"][k]} == {"total"}


# ---- level is not lowered to get a nicer status --------------------------------------------------- #
def test_the_gate_keeps_the_catalog_level_when_a_v1_check_would_lower_it(raw):
    """No SWIFT on the master: V1 says minor, the catalog says Critical. Until the Controller decides, BLOCKED stays."""
    assert any(d.v1_code == "PAY-004" and d.v1_level in (Severity.MINOR, Severity.MAJOR)
               for d in PENDING_CONTROLLER_DOWNGRADES)
    assert catalog.from_v1("PAY-004").level == Severity.CRITICAL
    payload = make(raw)
    payload["verified_beneficiary"]["swift"] = None
    readiness, open_rules, _ = gate(payload)
    assert readiness == "BLOCKED" and open_rules["RULE-023"] == ("ABSTAIN", "critical")


def test_an_open_critical_rule_beats_a_pending_rule(raw):
    """A Critical ABSTAIN stops the run at step 2 even though other rules never reported (BRD 7)."""
    payload = make(raw, hist=None)
    payload.pop("packing_list")  # RULE-017 and its subjects can no longer report
    readiness, open_rules, verdict = gate(payload)
    assert readiness == "BLOCKED" and verdict["step"] == 2
    assert "RULE-036" in critical(open_rules) and open_rules.get("RULE-017", ("", ""))[0] != "PASSED"


# ---- B. a whole case, one group of data removed at a time (RuntimeCaseInput route) ------------- #
def full_case(*, history="CONFIRMED_NONE", provenance=True, po_approved=True, beneficiary=True, shipping_docs=True,
              lines=True, required_documents=None):
    line = {"sku": "SKU-1", "description": "widget", "qty": "100", "unit": "EA", "unit_price": "100.00",
            "amount": "10000.00"}
    po = {"doc_id": "x-po", "doc_type": "PO", "po_number": "PO-X", "po_revision": 2, "currency": "USD",
          "total": "10000.00", "incoterms": "FOB"}
    inv = {"doc_id": "x-inv", "doc_type": "INVOICE", "invoice_number": "INV-X", "currency": "USD",
           "total": "10000.00", "incoterms": "FOB", "shipment_ref": "SHP-X"}
    if lines:
        po["lines"], inv["lines"] = [line], [line]
    docs = [po, inv]
    if shipping_docs:
        docs += [{"doc_id": "x-pl", "doc_type": "PACKING_LIST", "invoice_ref": "INV-X", "shipment_ref": "SHP-X",
                  "consignee": "ACME", "packages": 10, "gross_weight_kg": "100", "net_weight_kg": "90",
                  "lines": [{"sku": "SKU-1", "qty": "100", "unit": "EA"}]},
                 {"doc_id": "x-bl", "doc_type": "BILL_OF_LADING", "bl_number": "BL-X", "shipment_ref": "SHP-X",
                  "consignee": "ACME", "packages": 10, "gross_weight_kg": "100", "is_draft": False}]
    master = {"tenant_id": "t-x", "supplier_id": "SUP-X", "payment_history_status": history}
    if po_approved:
        master.update(po_approved=True, po_approved_by="po.approver")
    if beneficiary:
        master.update(verified_bank_account="000111222", verified_swift="ABCDUS33", verified_bank_name="Bank",
                      verified_currency="USD", allowed_email_domains=["x.com"], verified_at="2026-01-01",
                      verified_by="controller", verified_method="callback", beneficiary_name="Supplier X")
    if provenance and history == "CONFIRMED_NONE":
        master.update(payment_history_source="AP export", payment_history_confirmed_by="ap.lead")
    if required_documents is not None:
        master["required_documents"] = required_documents
    return RuntimeCaseInput(case_id="X-1", document_inputs=docs, email_inputs=[], server_master_data=master)


def run_case(case):
    state, store = _build_runtime_state_with_store(case)
    try:
        pg = state["policy_gate"]
        open_rules = {x["rule_id"]: (x["status"], x["severity"]) for v in pg["obligations"].values() for x in v["open"]}
        return pg["readiness"], open_rules, pg["gate"]
    finally:
        store._db.close()


def test_a_fully_specified_case_is_ready():
    readiness, open_rules, _ = run_case(full_case())
    assert (readiness, open_rules) == ("READY", {})


@pytest.mark.parametrize("missing, blockers, dependents", [
    # without an approved PO there is no baseline: the rules that compare to it (currency, total vs PO) cannot decide
    pytest.param(dict(po_approved=False), {"RULE-001"}, {"RULE-003", "RULE-011"}, id="PO-approval-missing"),
    pytest.param(dict(beneficiary=False), {"RULE-020", "RULE-035"}, set(), id="verified-beneficiary-missing"),
    pytest.param(dict(history="UNKNOWN"), {"RULE-025", "RULE-036"}, set(), id="history-unknown"),
    pytest.param(dict(provenance=False), {"RULE-025", "RULE-036"}, set(), id="history-confirmed-without-source"),
])
def test_each_missing_group_is_blocked_by_its_own_critical_rules(missing, blockers, dependents):
    readiness, open_rules, verdict = run_case(full_case(**missing))
    assert readiness == "BLOCKED" and verdict["step"] == 2
    assert blockers <= critical(open_rules)
    assert critical(open_rules) == blockers | dependents  # nothing else: the cause is the one removed group


def test_missing_shipping_documents_are_a_gap_not_a_block():
    """Default required documents include the packing list and B/L; without them the shipping rules never report."""
    readiness, open_rules, verdict = run_case(full_case(shipping_docs=False))
    assert readiness == "NOT_ASSESSED" and verdict["step"] == 3
    assert open_rules["RULE-018"] == ("FAILED", "major") and critical(open_rules) == set()


def test_shipping_rules_stay_pending_even_when_the_due_basis_needs_no_shipping_documents():
    """Open question for the business (handoff section 4): RULE-012..017 have no applicability condition (BRD 8.3), so
    with only an invoice required they never report and the run is NOT_ASSESSED, never READY. Kept as the BRD says."""
    readiness, open_rules, verdict = run_case(full_case(shipping_docs=False, required_documents=["INVOICE"]))
    assert readiness == "NOT_ASSESSED" and verdict["step"] == 3
    assert {r for r, (st, _l) in open_rules.items() if st == "PENDING"} >= {"RULE-012", "RULE-013", "RULE-017"}
    assert "RULE-018" not in open_rules and critical(open_rules) == set()  # nothing is missing that was required


def test_documents_without_lines_leave_the_line_rules_open_not_blocked():
    readiness, open_rules, _ = run_case(full_case(lines=False))
    assert readiness in ("NEEDS_REVIEW", "NOT_ASSESSED") and critical(open_rules) == set()


def test_independent_blockers_are_all_listed_and_none_hides_the_history_cause():
    """What IND-DEV-003 / 008 look like as authored: only the document totals and one master field."""
    case = full_case(po_approved=False, beneficiary=False, history="UNKNOWN", shipping_docs=False, lines=False)
    readiness, open_rules, verdict = run_case(case)
    assert readiness == "BLOCKED"
    assert {"RULE-001", "RULE-020", "RULE-035", "RULE-025", "RULE-036"} <= critical(open_rules)
    reasons = " ".join(verdict["reasons"])
    for rid in ("RULE-001", "RULE-020", "RULE-035", "RULE-025", "RULE-036"):
        assert rid in reasons
    # fixing every data gap except the history leaves the history as the one remaining blocker
    readiness, open_rules, _ = run_case(full_case(history="UNKNOWN"))
    assert readiness == "BLOCKED" and critical(open_rules) == {"RULE-025", "RULE-036"}
    # and confirming it (with a source and a person) opens the way
    assert run_case(full_case())[0] == "READY"


def test_amount_scan_and_history_checks_belong_to_the_amount_obligation():
    """Where the blockers live: RULE-025 / 036 are OBL-AMT, RULE-011 is OBL-COM, RULE-001 is OBL-BASE."""
    assert [catalog.RULE_TO_OBL[r].value for r in ("RULE-025", "RULE-036", "RULE-011", "RULE-001", "RULE-020",
                                                    "RULE-035")] == ["OBL-AMT", "OBL-AMT", "OBL-COM", "OBL-BASE",
                                                                    "OBL-BEN", "OBL-PR"]
