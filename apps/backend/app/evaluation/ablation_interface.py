"""S4-08 Unified Ablation Benchmark Interface (V1 vs V1.75 vs V2, BRD v1.3 §18.1).

Defines the shared benchmark contract for comparing:
  * ``V1``: Fixed deterministic workflow (baseline)
  * ``V1.75``: Rule-based scheduler over Obligation Ledger
  * ``V2``: Goal-driven Tool-use Agent

Enforces honest reporting: ``V1.75`` or ``mocked_provider`` runs can NEVER be
labelled as ``live_llm`` Agent V2.
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Any, Optional, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.evaluation.independent_dataset import RuntimeCaseInput


class BenchmarkVariant(str, Enum):
    V1 = "V1"
    V1_75 = "V1.75"
    V2 = "V2"


class ExecutionMode(str, Enum):
    DETERMINISTIC = "deterministic"
    MOCKED_PROVIDER = "mocked_provider"
    LIVE_LLM = "live_llm"


_FORBIDDEN_LIVE_PROVIDER_MODES = frozenset({"deterministic", "deterministic_fallback", "injected"})
_FORBIDDEN_LIVE_PROVIDERS = frozenset({"mock", "mocked_smoke_v2", "v1_75_rule_scheduler", "scripted"})


def _validate_honest_execution(
    variant: BenchmarkVariant,
    execution_mode: ExecutionMode,
    ran_investigation: bool,
    actual_variant: Optional[str],
    provider_mode: Optional[str],
    provider_name: Optional[str],
) -> None:
    if variant in (BenchmarkVariant.V1, BenchmarkVariant.V1_75) and execution_mode == ExecutionMode.LIVE_LLM:
        raise ValueError(f"variant {variant.value} cannot be labelled as live_llm Agent V2")
    if execution_mode == ExecutionMode.LIVE_LLM and ran_investigation:
        if provider_mode in _FORBIDDEN_LIVE_PROVIDER_MODES:
            raise ValueError(f"live_llm run cannot have provider_mode={provider_mode!r}")
        if actual_variant and actual_variant != "v2":
            raise ValueError(f"live_llm run cannot have actual_variant={actual_variant!r}")
        if provider_name and provider_name.lower() in _FORBIDDEN_LIVE_PROVIDERS:
            raise ValueError(f"live_llm run cannot use non-live provider={provider_name!r}")


class VariantRunOutput(BaseModel):
    """Output produced by an adapter from ``RuntimeCaseInput`` only (zero ground-truth access)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    variant: BenchmarkVariant
    execution_mode: ExecutionMode
    requested_variant: Optional[str] = None
    actual_variant: Optional[str] = None
    provider_mode: Optional[str] = None
    provider_name: Optional[str] = None
    ran_investigation: bool = False
    skip_reason: Optional[str] = None
    template_fallback_used: bool = False
    skills_used: list[str] = Field(default_factory=list)
    evidence_refs_valid: bool = True
    cited_evidence_refs: list[str] = Field(default_factory=list)
    task_owners: list[str] = Field(default_factory=list)
    task_summaries: list[str] = Field(default_factory=list)
    predicted_gate: str
    predicted_findings: list[str] = Field(default_factory=list)
    obligations_assessed: dict[str, str] = Field(default_factory=dict)
    obligations_complete: bool = False
    investigation_outcome: Optional[str] = None
    has_actionable_tasks: bool = False
    has_structured_action_and_role: bool = False
    has_evidence_or_trace: bool = False
    tool_calls: int = 0
    stop_reason: Optional[str] = None
    latency_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    estimated_cost_usd: Decimal = Decimal("0")
    notes: Optional[str] = None

    @model_validator(mode="after")
    def _enforce_honest_mode(self) -> "VariantRunOutput":
        _validate_honest_execution(
            self.variant,
            self.execution_mode,
            self.ran_investigation,
            self.actual_variant,
            self.provider_mode,
            self.provider_name,
        )
        return self


class VariantCaseResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    variant: BenchmarkVariant
    execution_mode: ExecutionMode
    requested_variant: Optional[str] = None
    actual_variant: Optional[str] = None
    provider_mode: Optional[str] = None
    provider_name: Optional[str] = None
    ran_investigation: bool = False
    skip_reason: Optional[str] = None
    template_fallback_used: bool = False
    skills_used: list[str] = Field(default_factory=list)
    evidence_refs_valid: bool = True
    evidence_relevance_ok: Optional[bool] = None
    task_owner_correct: Optional[bool] = None
    recommended_action_correct: Optional[bool] = None
    expected_action_coverage: Optional[float] = None
    unsupported_extra_actions: int = 0
    escalation_correct: Optional[bool] = None
    predicted_gate: str
    expected_gate: str
    gate_correct: bool
    predicted_findings: list[str] = Field(default_factory=list)
    expected_findings: list[str] = Field(default_factory=list)
    obligations_complete: bool = False
    critical_miss: bool = False
    critical_finding_miss: bool = False
    unsafe_ready: bool = False
    false_blocking: bool = False
    investigation_quality_passed: bool = False
    investigation_resolved_correctly: bool = False
    mapped_predicted_findings: list[str] = Field(default_factory=list)
    tool_calls: int = 0
    latency_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    estimated_cost_usd: Decimal = Decimal("0")
    stop_reason: Optional[str] = None
    notes: Optional[str] = None

    @model_validator(mode="after")
    def _enforce_honest_mode(self) -> "VariantCaseResult":
        _validate_honest_execution(
            self.variant,
            self.execution_mode,
            self.ran_investigation,
            self.actual_variant,
            self.provider_mode,
            self.provider_name,
        )
        return self


class VariantRunner(Protocol):
    variant: BenchmarkVariant
    execution_mode: ExecutionMode

    def run_runtime_case(self, runtime_input: RuntimeCaseInput) -> VariantRunOutput: ...


class PerCaseComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    scenario_type: str
    expected_gate: str
    v1_gate: Optional[str] = None
    v175_gate: Optional[str] = None
    v2_gate: Optional[str] = None
    v175_resolved: bool = False
    v2_resolved: bool = False
    v2_vs_v175_delta: str = "tie_fail"  # v2_better | v175_better | tie_pass | tie_fail
    notes: Optional[str] = None


class AblationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_version: str
    dataset_status: str
    split: str = "dev"
    git_commit_sha: Optional[str] = None
    model_version: Optional[str] = None
    rule_mapping_version: str = "1.0.0"
    scoring_version: str = "2.2.0-tier-c-semantic"
    variant: BenchmarkVariant
    execution_mode: ExecutionMode
    total_cases: int
    gate_accuracy: float
    finding_precision: float = 0.0
    finding_recall: float = 0.0
    finding_fpr: float = 0.0
    fpr_denominator_note: str = "clean_cases_only (fp_cases / (fp_cases + tn_cases))"
    false_blocking_count: int = 0
    critical_misses: int
    critical_finding_misses: int = 0
    critical_finding_recall: float = 1.0
    unsafe_ready_count: int = 0
    benchmark_scope: str = "verification_and_investigation_structured_fixtures"
    obligation_completeness_rate: float = 0.0
    investigation_completion_rate: float
    all_cases: int = 0
    investigation_cases_count: int = 0
    investigation_required_cases: int = 0
    investigation_attempted_cases: int = 0
    investigation_quality_passed_cases: int = 0
    investigation_quality_rate: float = 0.0
    resolved_investigation_cases: int = 0
    investigation_only_resolution_rate: float = 0.0
    end_to_end_success_rate: float = 0.0
    template_fallback_count: int = 0
    template_fallback_cases: int = 0
    evidence_correctness_rate: float = 0.0
    task_owner_correctness_rate: float = 0.0
    recommended_action_correctness_rate: float = 0.0
    no_progress_count: int = 0
    total_tool_calls: int = 0
    stop_reason_counts: dict[str, int] = Field(default_factory=dict)
    rule_breakdown: dict[str, dict[str, int]] = Field(default_factory=dict)
    median_latency_ms: float
    p95_latency_ms: float = 0.0
    total_tokens_in: int
    total_tokens_out: int
    total_estimated_cost_usd: str
    avg_cost_per_tx_usd: str = "0"
    limitations: list[str] = Field(default_factory=list)
    case_results: list[VariantCaseResult] = Field(default_factory=list)
