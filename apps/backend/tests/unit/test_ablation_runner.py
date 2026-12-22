"""S4-08 Unit Tests: Executable Ablation Benchmark Runner & Ground-Truth Isolation."""

from __future__ import annotations

import pytest

from app.core.paths import REPO_ROOT
from app.evaluation.ablation_interface import BenchmarkVariant, ExecutionMode, VariantRunOutput
from app.evaluation.independent_dataset import RuntimeCaseInput, load_jsonl_cases
from app.evaluation.s4_ablation_runner import (
    V175RuleSchedulerAdapter,
    V1FixedWorkflowAdapter,
    V2AgentAdapter,
    build_runtime_state,
    make_mocked_v2_provider,
    run_dev_smoke,
    run_variant_benchmark,
)


def test_adapter_only_receives_runtime_input_never_ground_truth():
    ds_dir = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    cases, errs = load_jsonl_cases(ds_dir / "dev_candidate.jsonl")
    assert not errs and cases

    # Directly passing IndependentEvalCase into build_runtime_state is rejected
    with pytest.raises(TypeError, match="RuntimeCaseInput"):
        build_runtime_state(cases[0])  # type: ignore[arg-type]

    seen_types: list[type] = []
    seen_keys: list[set[str]] = []

    class SpyAdapter:
        variant = BenchmarkVariant.V1
        execution_mode = ExecutionMode.DETERMINISTIC

        def run_runtime_case(self, runtime_input: RuntimeCaseInput) -> VariantRunOutput:
            seen_types.append(type(runtime_input))
            seen_keys.append(set(runtime_input.model_dump().keys()))
            return VariantRunOutput(
                case_id=runtime_input.case_id,
                variant=self.variant,
                execution_mode=self.execution_mode,
                predicted_gate="NOT_ASSESSED",
            )

    run_variant_benchmark(
        SpyAdapter(),
        cases[:3],
        dataset_version="2.0.0-candidate",
        dataset_status="candidate_pending_independent_review",
        split="dev",
    )
    assert all(t is RuntimeCaseInput for t in seen_types)
    for keys in seen_keys:
        assert not any(k.startswith("expected_") for k in keys)
        assert "human_confirmation_requirements" not in keys


def test_v2_adapter_refuses_live_mode_when_api_key_missing(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="refusing to silently substitute V1.75"):
        V2AgentAdapter(provider_factory=None)


def test_executable_ablation_runner_v1_v175_and_mocked_v2(tmp_path):
    summary = run_dev_smoke(split="dev", use_live_v2=False, out_dir=tmp_path)
    assert summary["dataset_status"] == "candidate_pending_independent_review"
    assert len(summary["reports"]) == 3

    by_variant = {r["variant"]: r for r in summary["reports"]}
    assert by_variant["V1"]["execution_mode"] == "deterministic"
    assert by_variant["V1.75"]["execution_mode"] == "deterministic"
    # Mocked V2 must NEVER be reported as live_llm
    assert by_variant["V2"]["execution_mode"] == "mocked_provider"

    for r in summary["reports"]:
        assert r["total_cases"] == 10
        assert 0.0 <= r["gate_accuracy"] <= 1.0
        assert 0.0 <= r["finding_precision"] <= 1.0
        assert 0.0 <= r["finding_recall"] <= 1.0
        assert 0.0 <= r["finding_fpr"] <= 1.0
        assert r["p95_latency_ms"] >= r["median_latency_ms"] >= 0.0
        assert isinstance(r["stop_reason_counts"], dict)

    assert len(summary["v2_vs_v175_comparison"]) == 10
    assert (tmp_path / "s4_ablation_dev_smoke.json").exists()
    assert (tmp_path / "s4_ablation_dev_smoke.md").exists()


def test_adapters_run_individually_without_error():
    ds_dir = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    cases, errs = load_jsonl_cases(ds_dir / "dev_candidate.jsonl")
    assert not errs
    rt = cases[0].to_runtime_input()
    out1 = V1FixedWorkflowAdapter().run_runtime_case(rt)
    out175 = V175RuleSchedulerAdapter().run_runtime_case(rt)
    out2 = V2AgentAdapter(provider_factory=make_mocked_v2_provider).run_runtime_case(rt)
    assert out1.variant == BenchmarkVariant.V1
    assert out175.variant == BenchmarkVariant.V1_75
    assert out2.variant == BenchmarkVariant.V2
    assert out2.execution_mode == ExecutionMode.MOCKED_PROVIDER


def test_strict_scoring_never_marks_wrong_gate_as_resolved_and_tracks_unsafe_ready():
    from app.evaluation.independent_dataset import CaseGroundTruth, Difficulty
    from app.evaluation.s4_ablation_runner import score_case

    gt_blocked = CaseGroundTruth(
        case_id="CASE-STRICT-1",
        scenario_type="beneficiary_bank_change",
        difficulty=Difficulty.HARD,
        split="dev",
        expected_extracted_fields={},
        expected_risk_findings=["RULE-021"],
        expected_obligation_statuses={"OBL-BEN": "FAILED"},
        expected_policy_gate="BLOCKED",
        expected_evidence_references=["doc-1"],
        expected_investigation_outcome="callback_master_phone",
        human_confirmation_requirements=["ap_callback"],
    )
    # Wrong gate (NEEDS_REVIEW instead of BLOCKED) must NOT be counted as resolved
    wrong_gate_out = VariantRunOutput(
        case_id="CASE-STRICT-1",
        variant=BenchmarkVariant.V2,
        execution_mode=ExecutionMode.MOCKED_PROVIDER,
        predicted_gate="NEEDS_REVIEW",
        predicted_findings=["PAY-002"],
        has_actionable_tasks=True,
        stop_reason="WAITING_HUMAN",
    )
    res_wrong = score_case(wrong_gate_out, gt_blocked)
    assert res_wrong.gate_correct is False
    assert res_wrong.investigation_resolved_correctly is False

    # Unsafe READY on NEEDS_REVIEW case must set unsafe_ready=True
    gt_review = gt_blocked.model_copy(update={"expected_policy_gate": "NEEDS_REVIEW"})
    unsafe_out = wrong_gate_out.model_copy(update={"predicted_gate": "READY", "predicted_findings": []})
    res_unsafe = score_case(unsafe_out, gt_review)
    assert res_unsafe.unsafe_ready is True
    assert res_unsafe.investigation_resolved_correctly is False


def test_refuses_official_holdout_run_on_unlocked_candidate_dataset(tmp_path):
    with pytest.raises(ValueError, match="Refusing official holdout benchmark on unlocked dataset"):
        run_dev_smoke(split="holdout", use_live_v2=False, allow_unlocked_holdout=False, out_dir=tmp_path)


def test_honest_runtime_adapter_respects_unapproved_po_and_missing_docs():
    # Missing po_approved in server_master_data MUST default to False (fail-closed, never assumed approved)
    rt = RuntimeCaseInput(
        case_id="HONEST-1",
        document_inputs=[
            {"doc_id": "po-1", "doc_type": "PO", "po_number": "PO-1", "currency": "USD", "total": "1000.00"},
            {"doc_id": "inv-1", "doc_type": "INVOICE", "invoice_number": "INV-1", "currency": "USD", "total": "1000.00"},
        ],
        email_inputs=[],
        server_master_data={"tenant_id": "t-eval", "payment_history_status": "CONFIRMED_NONE"},
    )
    state = build_runtime_state(rt)
    assert state["payload"]["po"]["approved"] is False
    assert state["payload"]["packing_list"] is None
    assert state["payload"]["bill_of_lading"] is None


def test_strict_scoring_rejects_partial_finding_match():
    from app.evaluation.independent_dataset import CaseGroundTruth, Difficulty
    from app.evaluation.s4_ablation_runner import score_case

    gt = CaseGroundTruth(
        case_id="CASE-PARTIAL-1",
        scenario_type="beneficiary_bank_change",
        difficulty=Difficulty.HARD,
        split="dev",
        expected_extracted_fields={},
        expected_risk_findings=["RULE-021", "RULE-023"],
        expected_obligation_statuses={"OBL-BEN": "FAILED"},
        expected_policy_gate="BLOCKED",
        expected_evidence_references=["doc-1"],
        expected_investigation_outcome="callback_master_phone",
        human_confirmation_requirements=["ap_callback"],
    )
    partial_out = VariantRunOutput(
        case_id="CASE-PARTIAL-1",
        variant=BenchmarkVariant.V2,
        execution_mode=ExecutionMode.MOCKED_PROVIDER,
        predicted_gate="BLOCKED",
        predicted_findings=["PAY-002"],  # maps to RULE-021 only; missing RULE-023
        has_actionable_tasks=True,
        stop_reason="WAITING_HUMAN",
    )
    scored = score_case(partial_out, gt)
    assert scored.gate_correct is True
    assert scored.investigation_resolved_correctly is False


def test_s1a_live_v2_ready_case_does_not_crash_and_records_skip_reason(monkeypatch):
    """S1-A: Gate READY returns ran=False without variant; LIVE_LLM adapter must NOT crash."""
    from app.agents.providers import anthropic_provider

    class _DummyLiveAnthropic:
        name = "anthropic"
        model = "claude-test-live"

        def complete(self, system, messages, tools):  # pragma: no cover - must never be called on READY
            raise AssertionError("LLM must never be called when Policy Gate is READY")

    monkeypatch.setattr(anthropic_provider, "available", lambda: True)
    monkeypatch.setattr(anthropic_provider, "AnthropicProvider", _DummyLiveAnthropic)

    ds_dir = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    cases, errs = load_jsonl_cases(ds_dir / "dev_candidate.jsonl")
    assert not errs
    ready_case = next(c for c in cases if c.case_id == "IND-DEV-001")

    adapter = V2AgentAdapter(provider_factory=None)
    assert adapter.execution_mode == ExecutionMode.LIVE_LLM
    out = adapter.run_runtime_case(ready_case.to_runtime_input())
    assert out.predicted_gate == "READY"
    assert out.ran_investigation is False
    assert out.stop_reason == "SKIPPED_READY"
    assert out.provider_mode == "not_invoked"
    assert out.actual_variant is None
    assert out.skip_reason and "READY" in out.skip_reason
    assert out.tool_calls == 0
    assert out.template_fallback_used is False


def test_s1a_no_eligible_skill_does_not_crash_and_never_counts_template_fallback(monkeypatch):
    """S1-A: When no skill covers open obligations, ran=False must not crash LIVE_LLM and template tasks are not agent success."""
    from app.agents.providers import anthropic_provider
    from app.agents.runtime import service as runtime_service

    class _DummyLiveAnthropic:
        name = "anthropic"
        model = "claude-test-live"

        def complete(self, system, messages, tools):  # pragma: no cover
            raise AssertionError("LLM must not be called when no skill is eligible")

    monkeypatch.setattr(anthropic_provider, "available", lambda: True)
    monkeypatch.setattr(anthropic_provider, "AnthropicProvider", _DummyLiveAnthropic)
    monkeypatch.setattr(runtime_service, "active_skills", lambda opens: [])

    ds_dir = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    cases, _ = load_jsonl_cases(ds_dir / "dev_candidate.jsonl")
    blocked_case = next(c for c in cases if c.case_id == "IND-DEV-007")

    adapter = V2AgentAdapter(provider_factory=None)
    out = adapter.run_runtime_case(blocked_case.to_runtime_input())
    assert out.predicted_gate == "BLOCKED"
    assert out.ran_investigation is False
    assert out.stop_reason == "NO_ELIGIBLE_SKILL"
    assert out.provider_mode == "not_invoked"
    assert out.skip_reason and "no investigation skill" in out.skip_reason.lower()
    assert out.template_fallback_used is True
    # Template fallback tasks MUST NOT be counted as agent-created actionable tasks
    assert out.has_actionable_tasks is False
    assert out.has_structured_action_and_role is False


def test_s1a_live_v2_success_verifies_real_live_provider_mode(monkeypatch):
    """S1-A: Live V2 passes provider=None to evaluate() so service stamps provider_mode='live' (never 'injected')."""
    from app.agents.providers import anthropic_provider
    from app.agents.providers.base import ModelTurn
    from app.agents.providers.scripted import call as tool_call

    class _SimulatedLiveAnthropic:
        name = "anthropic"
        model = "claude-sonnet-live-sim"

        def __init__(self) -> None:
            self._step = 0

        def complete(self, system, messages, tools):
            allowed = {t["name"] for t in tools}
            self._step += 1
            if self._step == 1 and "select_skill" in allowed:
                return ModelTurn(
                    tool_calls=[tool_call("select_skill", skill_id="SKILL-007", reason="Investigate OBL-BEN")],
                    tokens_in=120,
                    tokens_out=30,
                )
            if self._step == 2 and "create_task" in allowed:
                return ModelTurn(
                    tool_calls=[
                        tool_call(
                            "create_task",
                            owner_role="AP",
                            title="Callback verified master phone to confirm bank change",
                            closes="OBL-BEN",
                            evidence_refs=["PAY-002"],
                        )
                    ],
                    tokens_in=150,
                    tokens_out=45,
                )
            return ModelTurn(
                tool_calls=[
                    tool_call(
                        "finish",
                        summary="Beneficiary mismatch investigated; AP callback required.",
                        outcome="needs_human",
                        evidence_refs=["PAY-002"],
                    )
                ],
                tokens_in=110,
                tokens_out=25,
            )

    monkeypatch.setattr(anthropic_provider, "available", lambda: True)
    monkeypatch.setattr(anthropic_provider, "AnthropicProvider", _SimulatedLiveAnthropic)

    ds_dir = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    cases, _ = load_jsonl_cases(ds_dir / "dev_candidate.jsonl")
    blocked_case = next(c for c in cases if c.case_id == "IND-DEV-007")

    adapter = V2AgentAdapter(provider_factory=None)
    out = adapter.run_runtime_case(blocked_case.to_runtime_input())
    assert out.execution_mode == ExecutionMode.LIVE_LLM
    assert out.ran_investigation is True
    assert out.requested_variant == "v2"
    assert out.actual_variant == "v2"
    assert out.provider_mode == "live"
    assert out.provider_name == "anthropic"
    assert out.has_actionable_tasks is True
    assert out.template_fallback_used is False
    assert out.tokens_in == 380
    assert out.tokens_out == 100
    assert out.estimated_cost_usd > 0


def test_s1a_live_v2_refuses_silent_deterministic_fallback(monkeypatch):
    """S1-A: If service falls back to V1.75 deterministic_fallback, LIVE_LLM adapter MUST refuse to label it live_llm."""
    from app.agents.providers import anthropic_provider
    from app.agents.providers.base import ProviderError

    class _InitOkThenFail:
        calls = 0
        name = "anthropic"
        model = "claude-test"

        def __init__(self) -> None:
            _InitOkThenFail.calls += 1
            if _InitOkThenFail.calls > 1:
                raise ProviderError("provider became unavailable mid-run")

    monkeypatch.setattr(anthropic_provider, "available", lambda: True)
    monkeypatch.setattr(anthropic_provider, "AnthropicProvider", _InitOkThenFail)

    ds_dir = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    cases, _ = load_jsonl_cases(ds_dir / "dev_candidate.jsonl")
    blocked_case = next(c for c in cases if c.case_id == "IND-DEV-007")

    adapter = V2AgentAdapter(provider_factory=None)
    with pytest.raises(RuntimeError, match="refusing to label non-live run as live_llm"):
        adapter.run_runtime_case(blocked_case.to_runtime_input())


def test_s1a_provider_timeout_records_system_failure_and_excludes_template_fallback(monkeypatch):
    """S1-A: Provider timeout -> SYSTEM_FAILURE, template_fallback_used=True, has_actionable_tasks=False, resolved=False."""
    from app.agents.providers.base import ProviderError
    from app.evaluation.s4_ablation_runner import score_case

    class _TimeoutProvider:
        name = "mocked_timeout"
        model = "mocked-timeout"

        def complete(self, system, messages, tools):
            raise ProviderError("Request timed out after 30s")

    ds_dir = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    cases, _ = load_jsonl_cases(ds_dir / "dev_candidate.jsonl")
    blocked_case = next(c for c in cases if c.case_id == "IND-DEV-007")

    adapter = V2AgentAdapter(provider_factory=lambda _rt: _TimeoutProvider())
    out = adapter.run_runtime_case(blocked_case.to_runtime_input())
    assert out.stop_reason == "SYSTEM_FAILURE"
    assert out.template_fallback_used is True
    assert out.has_actionable_tasks is False
    scored = score_case(out, blocked_case.to_ground_truth())
    assert scored.investigation_resolved_correctly is False


def test_s1a_honest_interface_rejects_live_llm_with_mock_or_fallback_metadata():
    """VariantRunOutput model validator must reject any live_llm output stamped with non-live provider metadata."""
    with pytest.raises(ValueError, match="provider_mode"):
        VariantRunOutput(
            case_id="BAD-LIVE-1",
            variant=BenchmarkVariant.V2,
            execution_mode=ExecutionMode.LIVE_LLM,
            ran_investigation=True,
            actual_variant="v2",
            provider_mode="deterministic_fallback",
            provider_name="v1_75_rule_scheduler",
            predicted_gate="BLOCKED",
        )
    with pytest.raises(ValueError, match="provider_mode"):
        VariantRunOutput(
            case_id="BAD-LIVE-2",
            variant=BenchmarkVariant.V2,
            execution_mode=ExecutionMode.LIVE_LLM,
            ran_investigation=True,
            actual_variant="v2",
            provider_mode="injected",
            provider_name="mocked_smoke_v2",
            predicted_gate="BLOCKED",
        )
