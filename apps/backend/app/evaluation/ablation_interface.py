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


class VariantRunOutput(BaseModel):
    """Output produced by an adapter from ``RuntimeCaseInput`` only (zero ground-truth access)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    variant: BenchmarkVariant
    execution_mode: ExecutionMode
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
        if self.variant in (BenchmarkVariant.V1, BenchmarkVariant.V1_75) and self.execution_mode == ExecutionMode.LIVE_LLM:
            raise ValueError(f"variant {self.variant.value} cannot be labelled as live_llm Agent V2")
        return self


class VariantCaseResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    variant: BenchmarkVariant
    execution_mode: ExecutionMode
    predicted_gate: str
    expected_gate: str
    gate_correct: bool
    predicted_findings: list[str] = Field(default_factory=list)
    expected_findings: list[str] = Field(default_factory=list)
    obligations_complete: bool = False
    critical_miss: bool = False
    critical_finding_miss: bool = False
    unsafe_ready: bool = False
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
        if self.variant in (BenchmarkVariant.V1, BenchmarkVariant.V1_75) and self.execution_mode == ExecutionMode.LIVE_LLM:
            raise ValueError(f"variant {self.variant.value} cannot be labelled as live_llm Agent V2")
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
    variant: BenchmarkVariant
    execution_mode: ExecutionMode
    total_cases: int
    gate_accuracy: float
    finding_precision: float = 0.0
    finding_recall: float = 0.0
    finding_fpr: float = 0.0
    critical_misses: int
    critical_finding_misses: int = 0
    critical_finding_recall: float = 1.0
    unsafe_ready_count: int = 0
    benchmark_scope: str = "verification_and_investigation_structured_fixtures"
    obligation_completeness_rate: float = 0.0
    investigation_completion_rate: float
    investigation_cases_count: int = 0
    investigation_only_resolution_rate: float = 0.0
    no_progress_count: int = 0
    total_tool_calls: int = 0
    stop_reason_counts: dict[str, int] = Field(default_factory=dict)
    median_latency_ms: float
    p95_latency_ms: float = 0.0
    total_tokens_in: int
    total_tokens_out: int
    total_estimated_cost_usd: str
    limitations: list[str] = Field(default_factory=list)
    case_results: list[VariantCaseResult] = Field(default_factory=list)
