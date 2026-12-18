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
