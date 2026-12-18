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

from app.evaluation.independent_dataset import IndependentEvalCase


class BenchmarkVariant(str, Enum):
    V1 = "V1"
    V1_75 = "V1.75"
    V2 = "V2"


class ExecutionMode(str, Enum):
    DETERMINISTIC = "deterministic"
    MOCKED_PROVIDER = "mocked_provider"
    LIVE_LLM = "live_llm"


class VariantCaseResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    variant: BenchmarkVariant
    execution_mode: ExecutionMode
    predicted_gate: str
    expected_gate: str
    gate_correct: bool
    critical_miss: bool = False
    investigation_resolved_correctly: bool = False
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

    def run_case(self, case: IndependentEvalCase) -> VariantCaseResult: ...


class AblationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_version: str
    dataset_status: str
    variant: BenchmarkVariant
    execution_mode: ExecutionMode
    total_cases: int
    gate_accuracy: float
    critical_misses: int
    investigation_completion_rate: float
    median_latency_ms: float
    total_tokens_in: int
    total_tokens_out: int
    total_estimated_cost_usd: str
    case_results: list[VariantCaseResult] = Field(default_factory=list)
