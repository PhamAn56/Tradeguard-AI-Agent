"""R27-02 — Tier C Semantic Rubric Negative & Coverage Tests.

Proves that the v2.2.0-tier-c-semantic rubric rejects:
1. A well-structured but semantically irrelevant task.
2. An existing but unrelated evidence reference (e.g. RULE-020 on a RULE-008 case).
3. An incorrect task owner.
4. Partial expected action coverage is accurately measured (e.g. 0.5 for 1/2 requirements).
5. Insufficient ground truth marks expected_action_coverage as None (unassessable).
"""

from __future__ import annotations

from app.evaluation.ablation_interface import BenchmarkVariant, ExecutionMode, VariantRunOutput
from app.evaluation.independent_dataset import CaseGroundTruth, Difficulty
from app.evaluation.s4_ablation_runner import score_case


def _gt(reqs: list[str] | None = None) -> CaseGroundTruth:
    return CaseGroundTruth(
        case_id="IND-SEM-01",
        scenario_type="invoice_po_mismatch",
        difficulty=Difficulty.HARD,
        split="dev",
        expected_extracted_fields={},
        expected_risk_findings=["RULE-008"],
        expected_obligation_statuses={"OBL-COM": "FAILED"},
        expected_policy_gate="BLOCKED",
        expected_evidence_references=["doc-inv-1", "email:e1"],
        expected_investigation_outcome="merchandiser_confirm_price",
        human_confirmation_requirements=(
            ["merchandiser confirm unit price amendment", "issue approved PO revision"]
            if reqs is None
            else reqs
        ),
    )


def _out(**overrides) -> VariantRunOutput:
    base = dict(
        case_id="IND-SEM-01",
        variant=BenchmarkVariant.V2,
        execution_mode=ExecutionMode.MOCKED_PROVIDER,
        ran_investigation=True,
        evidence_refs_valid=True,
        cited_evidence_refs=["RULE-008", "email:e1"],
        task_owners=["merchandiser"],
        task_summaries=["Confirm unit price amendment for SKU and issue approved PO revision (RULE-008)"],
        predicted_gate="BLOCKED",
        predicted_findings=["RULE-008"],
        obligations_complete=True,
        has_actionable_tasks=True,
        has_structured_action_and_role=True,
        has_evidence_or_trace=True,
        stop_reason="WAITING_HUMAN",
    )
    base.update(overrides)
    return VariantRunOutput(**base)


def test_r27_02_well_structured_irrelevant_task_fails():
    res = score_case(
        _out(task_summaries=["Order office coffee beans for pantry breakroom"]),
        _gt(),
    )
    assert res.expected_action_coverage == 0.0
    assert res.unsupported_extra_actions == 1
    assert res.recommended_action_correct is False
    assert res.investigation_quality_passed is False


def test_r27_02_existing_but_unrelated_evidence_reference_fails():
    res = score_case(
        _out(cited_evidence_refs=["RULE-020"]),  # valid rule ID, but unrelated to RULE-008
        _gt(),
    )
    assert res.evidence_relevance_ok is False
    assert res.investigation_quality_passed is False


def test_r27_02_incorrect_owner_fails():
    res = score_case(
        _out(task_owners=["forwarder"]),  # expected merchandiser
        _gt(),
    )
    assert res.task_owner_correct is False
    assert res.investigation_quality_passed is False


def test_r27_02_partial_expected_action_coverage_reported_accurately():
    res = score_case(
        _out(task_summaries=["Confirm unit price discrepancy with buyer"]),  # covers req 1, not req 2 (PO revision)
        _gt(),
    )
    assert res.expected_action_coverage == 0.5
    assert res.unsupported_extra_actions == 0
    assert res.investigation_quality_passed is True


def test_r27_02_insufficient_ground_truth_marks_unassessable_none():
    res = score_case(_out(), _gt(reqs=[]))
    assert res.expected_action_coverage is None
    assert res.recommended_action_correct is None
