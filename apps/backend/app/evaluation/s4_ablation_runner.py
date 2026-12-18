"""S4-08 Executable Ablation Benchmark Runner (V1 vs V1.75 vs V2, BRD v1.3 §18.1).

Strictly enforces ground-truth isolation:
  * Adapters ONLY receive ``RuntimeCaseInput`` (zero ``expected_*`` fields).
  * The evaluator holds ``CaseGroundTruth`` separately for scoring.
  * Live V2 requires ``ANTHROPIC_API_KEY``; mocked V2 or V1.75 fallback can NEVER
    be reported as ``live_llm`` Agent V2.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional

from app.agents.providers import anthropic_provider
from app.agents.providers.base import ModelProvider, ModelTurn
from app.agents.providers.scripted import ScriptedProvider, call as tool_call
from app.agents.resolution_agent.resolution import build_resolution
from app.agents.runtime.gate_bridge import gate_of, obligations_view
from app.agents.runtime.service import evaluate
from app.core.paths import REPO_ROOT
from app.schemas.transaction import (
    CheckConfig,
    DocType,
    Evidence,
    Invoice,
    LineItem,
    PaymentInstruction,
    PurchaseOrder,
    Sourced,
    TransactionContext,
    VerifiedBeneficiary,
)
from app.evaluation.ablation_interface import (
    AblationReport,
    BenchmarkVariant,
    ExecutionMode,
    PerCaseComparison,
    VariantCaseResult,
    VariantRunOutput,
    VariantRunner,
)
from app.evaluation.independent_dataset import (
    CaseGroundTruth,
    DatasetManifest,
    IndependentEvalCase,
    RuntimeCaseInput,
    load_jsonl_cases,
)
from app.agents.orchestrator.graph import Engine
from app.repositories.store import RunStore

_PRICE_IN_PER_1M = Decimal("3.00")
_PRICE_OUT_PER_1M = Decimal("15.00")


def _dec(val: Any, default: str = "0") -> Decimal:
    if val is None or val == "":
        return Decimal(default)
    return Decimal(str(val))


def _ev(doc_id: str, snippet: str) -> Evidence:
    return Evidence(doc_id=doc_id, page=1, snippet=snippet)


def build_runtime_state(runtime_input: RuntimeCaseInput) -> dict[str, Any]:
    """Convert ``RuntimeCaseInput`` (no ground truth) into a deterministic Engine run state."""
    if not isinstance(runtime_input, RuntimeCaseInput):
        raise TypeError("Adapters must only accept RuntimeCaseInput (never IndependentEvalCase or CaseGroundTruth)")

    master = runtime_input.server_master_data or {}
    tenant_id = str(master.get("tenant_id") or "t-eval-candidate")
    docs = runtime_input.document_inputs
    po_doc = next((d for d in docs if str(d.get("doc_type", "")).upper() == "PO"), None)
    inv_doc = next((d for d in docs if str(d.get("doc_type", "")).upper() == "INVOICE"), None)

    po_id = (po_doc or {}).get("doc_id") or f"{runtime_input.case_id.lower()}-po"
    inv_id = (inv_doc or {}).get("doc_id") or f"{runtime_input.case_id.lower()}-inv"
    currency = (inv_doc or po_doc or {}).get("currency") or "USD"
    po_total = _dec((po_doc or {}).get("total"), "10000.00")
    inv_total = _dec((inv_doc or {}).get("total"), "10000.00")
    supplier_id = str(master.get("supplier_id") or f"SUP-{runtime_input.case_id}")
    verified_acct = str(master.get("verified_bank_account") or "001122334455")
    verified_swift = str(master.get("verified_swift") or "BFTVVNVX")
    inv_acct = str((inv_doc or {}).get("bank_account") or verified_acct)
    inv_swift = str((inv_doc or {}).get("swift") or verified_swift)
    po_num = str((po_doc or {}).get("po_number") or f"PO-{runtime_input.case_id}")
    inv_num = str((inv_doc or {}).get("invoice_number") or f"INV-{runtime_input.case_id}")

    po = PurchaseOrder(
        doc_id=po_id,
        tenant_id=tenant_id,
        approved=True,
        supplier_id=supplier_id,
        po_number=Sourced(value=po_num, source=_ev(po_id, po_num)),
        currency=Sourced(value=currency, source=_ev(po_id, currency)),
        total=Sourced(value=po_total, source=_ev(po_id, str(po_total))),
        lines=[
            LineItem(
                sku="SKU-EVAL-1",
                description="Eval Item",
                qty=Sourced(value=Decimal("100"), source=_ev(po_id, "100")),
                unit_price=Sourced(value=(po_total / Decimal("100")), source=_ev(po_id, "unit")),
                amount=Sourced(value=po_total, source=_ev(po_id, str(po_total))),
            )
        ],
    )
    inv = Invoice(
        doc_id=inv_id,
        tenant_id=tenant_id,
        invoice_number=Sourced(value=inv_num, source=_ev(inv_id, inv_num)),
        po_refs=[po_num],
        currency=Sourced(value=currency, source=_ev(inv_id, currency)),
        total=Sourced(value=inv_total, source=_ev(inv_id, str(inv_total))),
        lines=[
            LineItem(
                sku="SKU-EVAL-1",
                description="Eval Item",
                qty=Sourced(value=Decimal("100"), source=_ev(inv_id, "100")),
                unit_price=Sourced(value=(inv_total / Decimal("100")), source=_ev(inv_id, "unit")),
                amount=Sourced(value=inv_total, source=_ev(inv_id, str(inv_total))),
            )
        ],
    )
    pi = PaymentInstruction(
        doc_id=f"{runtime_input.case_id.lower()}-pi",
        tenant_id=tenant_id,
        beneficiary_name=Sourced(value=f"Supplier {supplier_id}", source=_ev(inv_id, supplier_id)),
        account_number=Sourced(value=inv_acct, source=_ev(inv_id, inv_acct)),
        swift=Sourced(value=inv_swift, source=_ev(inv_id, inv_swift)),
        currency=Sourced(value=currency, source=_ev(inv_id, currency)),
        amount=Sourced(value=inv_total, source=_ev(inv_id, str(inv_total))),
    )
    verified = VerifiedBeneficiary(
        supplier_id=supplier_id,
        beneficiary_name=f"Supplier {supplier_id}",
        account_number=verified_acct,
        swift=verified_swift,
        currency=currency,
    )

    ctx = TransactionContext(
        tenant_id=tenant_id,
        transaction_id=f"TX-{runtime_input.case_id}",
        supplier_id=supplier_id,
        po=po,
        invoice=inv,
        payment_instruction=pi,
        verified_beneficiary=verified,
        config=CheckConfig(required_documents=[DocType.INVOICE]),
    )
    payload = ctx.model_dump(mode="json")
    hist_status = str(master.get("payment_history_status") or "CONFIRMED_NONE")
    if hist_status == "UNKNOWN":
        payload["_server_context"] = {
            "v2_readiness_status": "NOT_ASSESSED",
            "pending_v2_obligations": ["OBL-AMT"],
            "payment_history_status": "UNKNOWN",
        }
    store = RunStore(":memory:")
    try:
        state = Engine(store).run(payload)
    finally:
        store._db.close()
    return state


def _extract_failed_rules(state: dict[str, Any]) -> list[str]:
    findings = (state.get("decision") or {}).get("findings") or []
    return sorted({f["rule_id"] for f in findings if f.get("outcome") in ("fail", "abstain") and f.get("severity") != "info"})


def _obligations_summary(state: dict[str, Any]) -> tuple[dict[str, str], bool]:
    view = obligations_view(state)["obligations"]
    statuses = {k: v["status"] for k, v in view.items()}
    complete = all(s != "PENDING" for s in statuses.values())
    return statuses, complete


class V1FixedWorkflowAdapter:
    variant = BenchmarkVariant.V1
    execution_mode = ExecutionMode.DETERMINISTIC

    def run_runtime_case(self, runtime_input: RuntimeCaseInput) -> VariantRunOutput:
        t0 = time.perf_counter()
        state = build_runtime_state(runtime_input)
        gate = gate_of(state)
        obls, complete = _obligations_summary(state)
        res_tasks = build_resolution(state).get("tasks") or []
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return VariantRunOutput(
            case_id=runtime_input.case_id,
            variant=self.variant,
            execution_mode=self.execution_mode,
            predicted_gate=gate,
            predicted_findings=_extract_failed_rules(state),
            obligations_assessed=obls,
            obligations_complete=complete,
            investigation_outcome="no_investigation_needed" if gate == "READY" else "v1_template_only",
            has_actionable_tasks=bool(res_tasks),
            tool_calls=0,
            stop_reason="COMPLETED",
            latency_ms=latency_ms,
            tokens_in=0,
            tokens_out=0,
            estimated_cost_usd=Decimal("0"),
            notes="V1 fixed deterministic workflow (no tool-use investigation)",
        )


class V175RuleSchedulerAdapter:
    variant = BenchmarkVariant.V1_75
    execution_mode = ExecutionMode.DETERMINISTIC

    def run_runtime_case(self, runtime_input: RuntimeCaseInput) -> VariantRunOutput:
        t0 = time.perf_counter()
        state = build_runtime_state(runtime_input)
        ev_res = evaluate(
            state,
            store=None,
            variant="v1_75",
            emails=runtime_input.email_inputs,
            save=False,
        )
        gate = ev_res["gate_after"]
        obls, complete = _obligations_summary(state)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        ran = bool(ev_res.get("ran"))
        tasks = ev_res.get("tasks") or ev_res.get("template_fallback_tasks") or []
        outcome = "no_investigation_needed" if not ran else (ev_res.get("finish") or {}).get("outcome") or ev_res.get("stop_reason")
        return VariantRunOutput(
            case_id=runtime_input.case_id,
            variant=self.variant,
            execution_mode=self.execution_mode,
            predicted_gate=gate,
            predicted_findings=_extract_failed_rules(state),
            obligations_assessed=obls,
            obligations_complete=complete,
            investigation_outcome=str(outcome),
            has_actionable_tasks=bool(tasks),
            tool_calls=int(ev_res.get("tool_calls") or 0),
            stop_reason=ev_res.get("stop_reason") or ("SKIPPED_READY" if not ran else "COMPLETED"),
            latency_ms=latency_ms,
            tokens_in=0,
            tokens_out=0,
            estimated_cost_usd=Decimal("0"),
            notes="V1.75 deterministic rule-based scheduler",
        )


class V2AgentAdapter:
    """V2 Tool-use Agent adapter.

    If ``provider_factory`` is passed, runs with ``ExecutionMode.MOCKED_PROVIDER``.
    Otherwise requires a live ``AnthropicProvider`` (``ExecutionMode.LIVE_LLM``) and
    refuses to silently substitute V1.75 or mocked runs as live V2.
    """

    variant = BenchmarkVariant.V2

    def __init__(self, provider_factory: Optional[Callable[[RuntimeCaseInput], ModelProvider]] = None) -> None:
        self._provider_factory = provider_factory
        if provider_factory is not None:
            self.execution_mode = ExecutionMode.MOCKED_PROVIDER
        else:
            if not anthropic_provider.available():
                raise RuntimeError(
                    "Live Agent V2 requires ANTHROPIC_API_KEY and the 'agent' extra; "
                    "refusing to silently substitute V1.75 or mocked provider as live_llm."
                )
            self.execution_mode = ExecutionMode.LIVE_LLM

    def run_runtime_case(self, runtime_input: RuntimeCaseInput) -> VariantRunOutput:
        t0 = time.perf_counter()
        state = build_runtime_state(runtime_input)
        provider: ModelProvider = (
            self._provider_factory(runtime_input)
            if self._provider_factory is not None
            else anthropic_provider.AnthropicProvider()
        )
        ev_res = evaluate(
            state,
            store=None,
            provider=provider,
            variant="v2",
            emails=runtime_input.email_inputs,
            save=False,
        )
        if self.execution_mode == ExecutionMode.LIVE_LLM and ev_res.get("variant") != "v2":
            raise RuntimeError(f"Live V2 unexpectedly fell back to {ev_res.get('variant')}: {ev_res.get('note')}")

        gate = ev_res["gate_after"]
        obls, complete = _obligations_summary(state)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        ran = bool(ev_res.get("ran"))
        budget = ev_res.get("budget") or {}
        tok_in = int(budget.get("tokens_in") or 0)
        tok_out = int(budget.get("tokens_out") or 0)
        cost = (
            Decimal("0")
            if self.execution_mode != ExecutionMode.LIVE_LLM
            else ((Decimal(tok_in) * _PRICE_IN_PER_1M + Decimal(tok_out) * _PRICE_OUT_PER_1M) / Decimal("1000000")).quantize(
                Decimal("0.000001")
            )
        )
        tasks = ev_res.get("tasks") or ev_res.get("template_fallback_tasks") or []
        outcome = "no_investigation_needed" if not ran else (ev_res.get("finish") or {}).get("outcome") or ev_res.get("stop_reason")
        return VariantRunOutput(
            case_id=runtime_input.case_id,
            variant=self.variant,
            execution_mode=self.execution_mode,
            predicted_gate=gate,
            predicted_findings=_extract_failed_rules(state),
            obligations_assessed=obls,
            obligations_complete=complete,
            investigation_outcome=str(outcome),
            has_actionable_tasks=bool(tasks),
            tool_calls=int(ev_res.get("tool_calls") or 0),
            stop_reason=ev_res.get("stop_reason") or ("SKIPPED_READY" if not ran else "COMPLETED"),
            latency_ms=latency_ms,
            tokens_in=tok_in,
            tokens_out=tok_out,
            estimated_cost_usd=cost,
            notes="Mocked V2 provider (dev smoke only — NOT live LLM)" if self.execution_mode == ExecutionMode.MOCKED_PROVIDER else "Live Anthropic V2 agent",
        )


def make_mocked_v2_provider(_runtime_input: RuntimeCaseInput) -> ModelProvider:
    """Explicitly mocked provider for offline dev smoke tests (never labelled live_llm)."""
    return ScriptedProvider(
        turns=[
            ModelTurn(tool_calls=[tool_call("read_ledger")]),
            ModelTurn(
                tool_calls=[
                    tool_call("create_task", owner="AP", action="Human review required for open obligations", priority="high"),
                    tool_call("finish_investigation", outcome="needs_human", summary="Mocked smoke investigation complete"),
                ]
            ),
        ],
        model="mocked-smoke-v2",
    )


def score_case(output: VariantRunOutput, gt: CaseGroundTruth) -> VariantCaseResult:
    """Score adapter output against separate ``CaseGroundTruth``."""
    gate_correct = output.predicted_gate == gt.expected_policy_gate
    critical_miss = gt.expected_policy_gate == "BLOCKED" and output.predicted_gate == "READY"
    if gt.expected_policy_gate == "READY":
        resolved = output.predicted_gate == "READY"
    else:
        resolved = (not critical_miss) and (output.has_actionable_tasks or output.predicted_gate in ("BLOCKED", "NEEDS_REVIEW", "NOT_ASSESSED"))
    return VariantCaseResult(
        case_id=gt.case_id,
        variant=output.variant,
        execution_mode=output.execution_mode,
        predicted_gate=output.predicted_gate,
        expected_gate=gt.expected_policy_gate,
        gate_correct=gate_correct,
        predicted_findings=output.predicted_findings,
        expected_findings=gt.expected_risk_findings,
        obligations_complete=output.obligations_complete,
        critical_miss=critical_miss,
        investigation_resolved_correctly=resolved,
        tool_calls=output.tool_calls,
        latency_ms=output.latency_ms,
        tokens_in=output.tokens_in,
        tokens_out=output.tokens_out,
        estimated_cost_usd=output.estimated_cost_usd,
        stop_reason=output.stop_reason,
        notes=output.notes,
    )


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def run_variant_benchmark(
    adapter: VariantRunner,
    cases: list[IndependentEvalCase],
    *,
    dataset_version: str,
    dataset_status: str,
    split: str,
    limitations: Optional[list[str]] = None,
) -> AblationReport:
    results: list[VariantCaseResult] = []
    tp = fp = fn = tn_cases = fp_cases = 0

    for case in cases:
        # Strict boundary: adapter ONLY receives RuntimeCaseInput; GT stays in evaluator.
        runtime_input = case.to_runtime_input()
        gt = case.to_ground_truth()
        out = adapter.run_runtime_case(runtime_input)
        scored = score_case(out, gt)
        results.append(scored)

        pred_set = set(scored.predicted_findings)
        exp_set = set(scored.expected_findings)
        tp += len(pred_set & exp_set)
        fp += len(pred_set - exp_set)
        fn += len(exp_set - pred_set)
        if not exp_set:
            if pred_set:
                fp_cases += 1
            else:
                tn_cases += 1

    n = len(results) or 1
    latencies = [r.latency_ms for r in results]
    stop_counts = Counter(r.stop_reason or "UNKNOWN" for r in results)
    total_cost = sum((r.estimated_cost_usd for r in results), Decimal("0"))
    precision = round(tp / (tp + fp), 4) if (tp + fp) else (1.0 if fn == 0 else 0.0)
    recall = round(tp / (tp + fn), 4) if (tp + fn) else 1.0
    fpr = round(fp_cases / (fp_cases + tn_cases), 4) if (fp_cases + tn_cases) else 0.0

    return AblationReport(
        dataset_version=dataset_version,
        dataset_status=dataset_status,
        split=split,
        variant=adapter.variant,
        execution_mode=adapter.execution_mode,
        total_cases=len(results),
        gate_accuracy=round(sum(1 for r in results if r.gate_correct) / n, 4),
        finding_precision=precision,
        finding_recall=recall,
        finding_fpr=fpr,
        critical_misses=sum(1 for r in results if r.critical_miss),
        obligation_completeness_rate=round(sum(1 for r in results if r.obligations_complete) / n, 4),
        investigation_completion_rate=round(sum(1 for r in results if r.investigation_resolved_correctly) / n, 4),
        total_tool_calls=sum(r.tool_calls for r in results),
        stop_reason_counts=dict(stop_counts),
        median_latency_ms=round(statistics.median(latencies), 2) if latencies else 0.0,
        p95_latency_ms=_p95(latencies),
        total_tokens_in=sum(r.tokens_in for r in results),
        total_tokens_out=sum(r.tokens_out for r in results),
        total_estimated_cost_usd=str(total_cost),
        limitations=limitations or [],
        case_results=results,
    )


def build_v2_vs_v175_comparison(
    cases: list[IndependentEvalCase],
    v1_report: Optional[AblationReport],
    v175_report: AblationReport,
    v2_report: AblationReport,
) -> list[PerCaseComparison]:
    v1_map = {r.case_id: r for r in (v1_report.case_results if v1_report else [])}
    v175_map = {r.case_id: r for r in v175_report.case_results}
    v2_map = {r.case_id: r for r in v2_report.case_results}
    rows: list[PerCaseComparison] = []
    for c in cases:
        r1 = v1_map.get(c.case_id)
        r175 = v175_map[c.case_id]
        r2 = v2_map[c.case_id]
        if r2.investigation_resolved_correctly and not r175.investigation_resolved_correctly:
            delta = "v2_better"
        elif r175.investigation_resolved_correctly and not r2.investigation_resolved_correctly:
            delta = "v175_better"
        elif r2.investigation_resolved_correctly and r175.investigation_resolved_correctly:
            delta = "tie_pass"
        else:
            delta = "tie_fail"
        rows.append(
            PerCaseComparison(
                case_id=c.case_id,
                scenario_type=c.scenario_type,
                expected_gate=c.expected_policy_gate,
                v1_gate=r1.predicted_gate if r1 else None,
                v175_gate=r175.predicted_gate,
                v2_gate=r2.predicted_gate,
                v175_resolved=r175.investigation_resolved_correctly,
                v2_resolved=r2.investigation_resolved_correctly,
                v2_vs_v175_delta=delta,
                notes=r2.notes,
            )
        )
    return rows


def render_markdown_report(
    reports: list[AblationReport],
    comparisons: list[PerCaseComparison],
    *,
    dataset_dir: Path,
) -> str:
    lines = [
        "# S4-08 Ablation Benchmark Report (Dev Smoke)",
        "",
        f"- **Generated (UTC):** {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"- **Dataset:** `{dataset_dir.name}` (`{reports[0].dataset_version}`, status: `{reports[0].dataset_status}`, split: `{reports[0].split}`)",
        "- **Important Caveat:** This is a **dev smoke benchmark** on the unlocked candidate dataset before S2/S4 Policy Gate merge. Mocked V2 runs are explicitly labelled `mocked_provider` and are **NOT** live LLM Agent V2.",
        "",
        "## Summary Metrics",
        "",
        "| Variant | Execution Mode | Cases | Gate Acc | Finding P / R / FPR | Crit Misses | Obl Complete | Inv Resolved | Tool Calls | Latency p50/p95 (ms) | Tokens (in/out) | Est Cost (USD) |",
        "| :--- | :--- | ---: | ---: | :--- | ---: | ---: | ---: | ---: | :--- | :--- | ---: |",
    ]
    for r in reports:
        lines.append(
            f"| `{r.variant.value}` | `{r.execution_mode.value}` | {r.total_cases} | {r.gate_accuracy:.2%} | "
            f"{r.finding_precision:.2f} / {r.finding_recall:.2f} / {r.finding_fpr:.2f} | {r.critical_misses} | "
            f"{r.obligation_completeness_rate:.2%} | {r.investigation_completion_rate:.2%} | {r.total_tool_calls} | "
            f"{r.median_latency_ms} / {r.p95_latency_ms} | {r.total_tokens_in}/{r.total_tokens_out} | ${r.total_estimated_cost_usd} |"
        )
    lines.extend(
        [
            "",
            "## Per-Case Comparison: V2 vs V1.75",
            "",
            "| Case ID | Scenario | Expected Gate | V1 Gate | V1.75 Gate | V2 Gate | V1.75 Resolved | V2 Resolved | Delta |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- |",
        ]
    )
    for row in comparisons:
        lines.append(
            f"| `{row.case_id}` | `{row.scenario_type}` | `{row.expected_gate}` | `{row.v1_gate}` | "
            f"`{row.v175_gate}` | `{row.v2_gate}` | {row.v175_resolved} | {row.v2_resolved} | `{row.v2_vs_v175_delta}` |"
        )
    lines.extend(
        [
            "",
            "## Active Limitations",
            "",
            "- `datasets/evaluation/v2_candidate` is `candidate_pending_independent_review` (not locked independent holdout).",
            "- S4 Policy Gate (`S4-03`, `S4-04`) and S2 Human Control (`S2-04`, `S2-05`) are not yet merged into `main`, so V1 engine rules currently back the interim `gate_bridge`.",
            "- Re-run on the locked independent holdout with live `ANTHROPIC_API_KEY` after S2 and S4 merge for official BRD §18.1 acceptance.",
        ]
    )
    return "\n".join(lines) + "\n"


def run_dev_smoke(
    *,
    dataset_dir: Optional[Path] = None,
    split: str = "dev",
    use_live_v2: bool = False,
    out_dir: Optional[Path] = None,
) -> dict[str, Any]:
    ds_dir = dataset_dir or (REPO_ROOT / "datasets" / "evaluation" / "v2_candidate")
    manifest = DatasetManifest.model_validate_json((ds_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    fname = "dev_candidate.jsonl" if split == "dev" else "holdout_candidate.jsonl"
    cases, errs = load_jsonl_cases(ds_dir / fname)
    if errs:
        raise ValueError(f"Invalid dataset {fname}: {errs}")

    limitations = [
        f"Dataset status is {manifest.status.value} (not locked independent holdout).",
        "S4 Policy Gate (S4-03/S4-04) and S2 Human Control (S2-04/S2-05) not yet merged into main.",
    ]
    v1_rep = run_variant_benchmark(
        V1FixedWorkflowAdapter(),
        cases,
        dataset_version=manifest.version,
        dataset_status=manifest.status.value,
        split=split,
        limitations=limitations,
    )
    v175_rep = run_variant_benchmark(
        V175RuleSchedulerAdapter(),
        cases,
        dataset_version=manifest.version,
        dataset_status=manifest.status.value,
        split=split,
        limitations=limitations,
    )
    if use_live_v2:
        v2_adapter = V2AgentAdapter(provider_factory=None)
    else:
        v2_adapter = V2AgentAdapter(provider_factory=make_mocked_v2_provider)
        limitations_v2 = limitations + ["V2 executed with mocked_provider (offline dev smoke — NOT live LLM)."]
    v2_rep = run_variant_benchmark(
        v2_adapter,
        cases,
        dataset_version=manifest.version,
        dataset_status=manifest.status.value,
        split=split,
        limitations=limitations if use_live_v2 else limitations_v2,
    )

    comparisons = build_v2_vs_v175_comparison(cases, v1_rep, v175_rep, v2_rep)
    reports = [v1_rep, v175_rep, v2_rep]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset_version": manifest.version,
        "dataset_status": manifest.status.value,
        "split": split,
        "reports": [r.model_dump(mode="json") for r in reports],
        "v2_vs_v175_comparison": [c.model_dump(mode="json") for c in comparisons],
    }

    target_dir = out_dir or (REPO_ROOT / "evaluation" / "reports")
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "s4_ablation_dev_smoke.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (target_dir / "s4_ablation_dev_smoke.md").write_text(
        render_markdown_report(reports, comparisons, dataset_dir=ds_dir), encoding="utf-8"
    )
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run S4-08 Ablation Benchmark (V1 vs V1.75 vs V2)")
    parser.add_argument("--split", choices=["dev", "holdout"], default="dev")
    parser.add_argument("--live-v2", action="store_true", help="Require live ANTHROPIC_API_KEY for V2")
    args = parser.parse_args()
    summary = run_dev_smoke(split=args.split, use_live_v2=args.live_v2)
    print(
        json.dumps(
            [
                {
                    "variant": r["variant"],
                    "execution_mode": r["execution_mode"],
                    "cases": r["total_cases"],
                    "gate_accuracy": r["gate_accuracy"],
                    "critical_misses": r["critical_misses"],
                    "tool_calls": r["total_tool_calls"],
                }
                for r in summary["reports"]
            ],
            indent=2,
        )
    )
