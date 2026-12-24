"""INT-C07 defaults pending Controller review. Never feed candidate labels to the Gate."""

import pytest
from test_gate_controls import full_case, run_case

from app.core.paths import REPO_ROOT
from app.evaluation.independent_dataset import load_jsonl_cases


@pytest.fixture(scope="module")
def dev_inputs():
    path = REPO_ROOT / "datasets/evaluation/v2_candidate/dev_candidate.jsonl"
    cases, errors = load_jsonl_cases(path)
    assert not errors
    return {case.case_id: case.to_runtime_input() for case in cases}


@pytest.mark.parametrize(
    ("case_id", "failures"),
    [
        ("IND-DEV-005", {"RULE-008", "RULE-010"}),
        ("IND-DEV-006", {"RULE-008"}),
    ],
)
def test_price_mismatch_requires_review_even_with_supplier_email(dev_inputs, case_id, failures):
    readiness, open_rules, verdict = run_case(dev_inputs[case_id])
    assert (readiness, verdict["step"]) == ("NEEDS_REVIEW", 4)
    assert open_rules == {rid: ("FAILED", "major") for rid in failures}


@pytest.mark.parametrize(
    ("case_id", "blockers"),
    [
        ("IND-DEV-003", {"RULE-011", "RULE-025"}),
        ("IND-DEV-008", {"RULE-025", "RULE-036"}),
    ],
)
def test_unreadable_total_or_unknown_history_blocks_on_critical_abstentions(dev_inputs, case_id, blockers):
    readiness, open_rules, verdict = run_case(dev_inputs[case_id])
    assert (readiness, verdict["step"]) == ("BLOCKED", 2)
    critical = {rid: status for rid, (status, level) in open_rules.items() if level == "critical"}
    assert critical == dict.fromkeys(blockers, "ABSTAIN")


@pytest.mark.parametrize(
    ("missing", "pending"),
    [
        ({"PACKING_LIST", "BILL_OF_LADING"}, {12, 13, 14, 15, 16, 17}),
        ({"PACKING_LIST"}, {12, 13, 14, 15, 17}),
        ({"BILL_OF_LADING"}, {12, 13, 15}),
        (set(), set()),
    ],
)
def test_invoice_only_terms_still_require_shipment_check_results(missing, pending):
    case = full_case(required_documents=["INVOICE"])
    case.document_inputs[:] = [doc for doc in case.document_inputs if doc["doc_type"] not in missing]
    readiness, open_rules, verdict = run_case(case)
    assert (readiness, verdict["step"]) == (("NOT_ASSESSED", 3) if pending else ("READY", 5))
    assert {rid: status for rid, (status, _) in open_rules.items()} == {
        f"RULE-{number:03d}": "PENDING" for number in pending
    }
