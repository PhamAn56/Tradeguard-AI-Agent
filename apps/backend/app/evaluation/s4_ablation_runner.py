"""S4-08 Executable Ablation Benchmark Runner (V1 vs V1.75 vs V2, BRD v1.3 §18.1).

Strictly enforces:
  * Ground-truth isolation: adapters ONLY receive ``RuntimeCaseInput`` (zero ``expected_*``).
  * Honest runtime construction: no fabricated documents, no hardcoded ``approved=True``,
    no synthetic defaults masking missing mandatory documents or master data.
  * Strict scoring: ``investigation_resolved_correctly`` requires exact Gate match,
    zero unsafe READY, non-abnormal stop, and finding/action alignment (never passes
    merely because ``predicted_gate != "READY"``).
  * Benchmark integrity: validates dataset checksums before running, refuses official
    holdout runs on unlocked candidate datasets, stamps commit SHA & model version,
    and never overwrites dev reports with holdout reports.
  * Honest execution-mode reporting: mocked V2 or V1.75 fallback can NEVER be
    labelled as ``live_llm`` Agent V2.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional

from app.agents.orchestrator.graph import Engine
from app.agents.providers import anthropic_provider
from app.agents.providers.base import ModelProvider, ModelTurn
from app.agents.providers.scripted import ScriptedProvider, call as tool_call
from app.agents.resolution_agent.resolution import build_resolution
from app.agents.runtime.gate_bridge import gate_of, obligations_view
from app.agents.runtime.service import evaluate
from app.core.paths import REPO_ROOT
from app.policies.evaluate import evaluate_run
from app.policies.readiness import readiness_of
from app.schemas.v2_contracts import PaymentRequest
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
    DatasetStatus,
    IndependentEvalCase,
    RuntimeCaseInput,
    load_jsonl_cases,
    validate_dataset,
)
from app.harness.stop_reasons import ABNORMAL
from app.repositories.store import RunStore
from app.schemas.transaction import (
    BillOfLading,
    CheckConfig,
    DocType,
    Evidence,
    Invoice,
    LineItem,
    PackingList,
    PaymentInstruction,
    PurchaseOrder,
    Sourced,
    TransactionContext,
    VerifiedBeneficiary,
)

_PRICE_IN_PER_1M = Decimal("3.00")
_PRICE_OUT_PER_1M = Decimal("15.00")

RULE_MAPPING_VERSION = "2.1.0-s4-catalog-invariant-separated"

# Single source of truth: canonical V1 engine code -> S4 BRD v1.3 RULE-xxx from app.policies.catalog
from app.policies.catalog import RULES as S4_RULES, RuleKind as S4_RuleKind, V1_TO_RULE as V1_TO_V2_RULE_MAP  # noqa: E402


def _git_commit_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def _dec_opt(val: Any) -> Optional[Decimal]:
    if val is None or str(val).strip() == "":
        return None
    return Decimal(str(val))


def _ev(doc_id: str, snippet: str) -> Evidence:
    return Evidence(doc_id=doc_id, page=1, snippet=snippet)


def _sourced_opt(val: Any, doc_id: str) -> Sourced:
    if val is None or (isinstance(val, str) and not val.strip()):
        return Sourced(value=None)
    return Sourced(value=val, source=_ev(doc_id, str(val)))


def _build_lines(doc: dict[str, Any], doc_id: str) -> list[LineItem]:
    raw_lines = doc.get("lines")
    if isinstance(raw_lines, list) and raw_lines:
        items: list[LineItem] = []
        for idx, ln in enumerate(raw_lines):
            qty = _dec_opt(ln.get("qty"))
            up = _dec_opt(ln.get("unit_price"))
            amt = _dec_opt(ln.get("amount"))
            items.append(
                LineItem(
                    sku=ln.get("sku") or f"LINE-{idx + 1}",
                    description=ln.get("description") or "",
                    qty=_sourced_opt(qty, doc_id),
                    unit=_sourced_opt(ln.get("unit"), doc_id),
                    unit_price=_sourced_opt(up, doc_id),
                    amount=_sourced_opt(amt, doc_id),
                )
            )
        return items
    # If no explicit lines were provided, only reflect total if actually present (never fabricate defaults)
    tot = _dec_opt(doc.get("total"))
    if tot is None:
        return []
    return [
        LineItem(
            sku="SKU-TOTAL",
            description="Summary line",
            qty=_sourced_opt(Decimal("1"), doc_id),
            unit=_sourced_opt(doc.get("unit"), doc_id),
            unit_price=_sourced_opt(tot, doc_id),
            amount=_sourced_opt(tot, doc_id),
        )
    ]


def _build_runtime_state_with_store(runtime_input: RuntimeCaseInput) -> tuple[dict[str, Any], RunStore]:
    """Convert ``RuntimeCaseInput`` (zero ground truth) into an integrated S4 Policy Gate run state.

    Uses real ``RunStore`` + S1 PaymentRequest/PaymentHistory + ``Engine`` + S4 ``evaluate_run``
    (canonical Policy Gate & 6-Obligation Ledger). Never fabricates missing documents, never
    defaults ``po_approved`` to True, and never invents payment history provenance.
    """
    if not isinstance(runtime_input, RuntimeCaseInput):
        raise TypeError("Adapters must only accept RuntimeCaseInput (never IndependentEvalCase or CaseGroundTruth)")

    master = runtime_input.server_master_data or {}
    tenant_id = str(master.get("tenant_id") or "t-eval-candidate")
    supplier_id = master.get("supplier_id")
    docs = runtime_input.document_inputs

    po_doc = next((d for d in docs if str(d.get("doc_type", "")).upper() == "PO"), None)
    inv_doc = next((d for d in docs if str(d.get("doc_type", "")).upper() == "INVOICE"), None)
    pl_doc = next((d for d in docs if str(d.get("doc_type", "")).upper() == "PACKING_LIST"), None)
    bl_doc = next((d for d in docs if str(d.get("doc_type", "")).upper() == "BILL_OF_LADING"), None)
    pi_doc = next((d for d in docs if str(d.get("doc_type", "")).upper() == "PAYMENT_INSTRUCTION"), None)

    po: Optional[PurchaseOrder] = None
    if po_doc is not None:
        po_id = str(po_doc.get("doc_id") or f"{runtime_input.case_id.lower()}-po")
        po_approved = bool(master.get("po_approved", False))
        po = PurchaseOrder(
            doc_id=po_id,
            tenant_id=tenant_id,
            version=int(po_doc.get("po_revision") or po_doc.get("version") or 1),
            approved=po_approved,
            approved_by=master.get("po_approved_by") if po_approved else None,
            supplier_id=str(supplier_id) if supplier_id else None,
            po_number=_sourced_opt(po_doc.get("po_number"), po_id),
            currency=_sourced_opt(po_doc.get("currency"), po_id),
            incoterms=_sourced_opt(po_doc.get("incoterms"), po_id),
            total=_sourced_opt(_dec_opt(po_doc.get("total")), po_id),
            lines=_build_lines(po_doc, po_id),
        )

    inv: Optional[Invoice] = None
    if inv_doc is not None:
        inv_id = str(inv_doc.get("doc_id") or f"{runtime_input.case_id.lower()}-inv")
        po_refs = list(inv_doc.get("po_refs") or ([str(po_doc["po_number"])] if po_doc and po_doc.get("po_number") else []))
        inv = Invoice(
            doc_id=inv_id,
            tenant_id=tenant_id,
            invoice_number=_sourced_opt(inv_doc.get("invoice_number"), inv_id),
            po_refs=po_refs,
            shipment_ref=_sourced_opt(inv_doc.get("shipment_ref"), inv_id),
            currency=_sourced_opt(inv_doc.get("currency"), inv_id),
            incoterms=_sourced_opt(inv_doc.get("incoterms"), inv_id),
            total=_sourced_opt(_dec_opt(inv_doc.get("total")), inv_id),
            lines=_build_lines(inv_doc, inv_id),
        )

    pl: Optional[PackingList] = None
    if pl_doc is not None:
        pl_id = str(pl_doc.get("doc_id") or f"{runtime_input.case_id.lower()}-pl")
        pl = PackingList(
            doc_id=pl_id,
            tenant_id=tenant_id,
            invoice_ref=_sourced_opt(pl_doc.get("invoice_ref"), pl_id),
            shipment_ref=_sourced_opt(pl_doc.get("shipment_ref"), pl_id),
            consignee=_sourced_opt(pl_doc.get("consignee"), pl_id),
            packages=_sourced_opt(pl_doc.get("packages"), pl_id),
            gross_weight_kg=_sourced_opt(_dec_opt(pl_doc.get("gross_weight_kg")), pl_id),
            net_weight_kg=_sourced_opt(_dec_opt(pl_doc.get("net_weight_kg")), pl_id),
            lines=_build_lines(pl_doc, pl_id),
        )

    bl: Optional[BillOfLading] = None
    if bl_doc is not None:
        bl_id = str(bl_doc.get("doc_id") or f"{runtime_input.case_id.lower()}-bl")
        bl = BillOfLading(
            doc_id=bl_id,
            tenant_id=tenant_id,
            bl_number=_sourced_opt(bl_doc.get("bl_number"), bl_id),
            shipment_ref=_sourced_opt(bl_doc.get("shipment_ref"), bl_id),
            consignee=_sourced_opt(bl_doc.get("consignee"), bl_id),
            packages=_sourced_opt(bl_doc.get("packages"), bl_id),
            gross_weight_kg=_sourced_opt(_dec_opt(bl_doc.get("gross_weight_kg")), bl_id),
            is_draft=bool(bl_doc.get("is_draft", False)),
        )

    pi: Optional[PaymentInstruction] = None
    if pi_doc is not None:
        pi_id = str(pi_doc.get("doc_id") or f"{runtime_input.case_id.lower()}-pi")
        pi = PaymentInstruction(
            doc_id=pi_id,
            tenant_id=tenant_id,
            beneficiary_name=_sourced_opt(pi_doc.get("beneficiary_name"), pi_id),
            account_number=_sourced_opt(pi_doc.get("account_number"), pi_id),
            bank_name=_sourced_opt(pi_doc.get("bank_name"), pi_id),
            swift=_sourced_opt(pi_doc.get("swift"), pi_id),
            currency=_sourced_opt(pi_doc.get("currency"), pi_id),
            amount=_sourced_opt(_dec_opt(pi_doc.get("amount") or pi_doc.get("total")), pi_id),
            channel=pi_doc.get("channel"),
            sender_email=pi_doc.get("sender_email"),
        )

    verified: Optional[VerifiedBeneficiary] = None
    if master.get("verified_bank_account"):
        verified = VerifiedBeneficiary(
            supplier_id=str(supplier_id or f"SUP-{runtime_input.case_id}"),
            beneficiary_name=str(master.get("beneficiary_name") or f"Supplier {supplier_id}"),
            account_number=str(master["verified_bank_account"]),
            swift=master.get("verified_swift"),
            bank_name=master.get("verified_bank_name"),
            currency=master.get("verified_currency"),
            allowed_email_domains=list(master.get("allowed_email_domains") or []),
            verified_at=master.get("verified_at"),
            verified_by=master.get("verified_by"),
            method=master.get("verified_method"),
        )

    req_docs_raw = master.get("required_documents")
    if isinstance(req_docs_raw, list):
        req_docs = [DocType(str(x).upper()) for x in req_docs_raw]
    else:
        req_docs = [DocType.INVOICE, DocType.PACKING_LIST, DocType.BILL_OF_LADING]

    tx_id = f"TX-{runtime_input.case_id}"
    ctx = TransactionContext(
        tenant_id=tenant_id,
        transaction_id=tx_id,
        supplier_id=str(supplier_id) if supplier_id else None,
        po=po,
        invoice=inv,
        packing_list=pl,
        bill_of_lading=bl,
        payment_instruction=pi,
        verified_beneficiary=verified,
        config=CheckConfig(required_documents=req_docs),
    )

    store = RunStore(":memory:")
    now_dt = datetime.now(timezone.utc)
    inv_ref = str((inv_doc or {}).get("invoice_number") or f"INV-{runtime_input.case_id}")
    curr = str((pi_doc or inv_doc or po_doc or {}).get("currency") or "USD").upper()
    pr_amt = _dec_opt((pi_doc or inv_doc or po_doc or {}).get("amount") or (inv_doc or po_doc or {}).get("total")) or Decimal("1.00")

    # Seed server payment history ONLY when explicitly provided with provenance (never fabricated)
    hist_status = str(master.get("payment_history_status") or "UNKNOWN")
    if hist_status == "CONFIRMED_NONE" and supplier_id and master.get("payment_history_source") and master.get("payment_history_confirmed_by"):
        store.save_payment_history(
            tenant_id,
            str(supplier_id),
            inv_ref,
            curr,
            "CONFIRMED_NONE",
            [],
            source=str(master["payment_history_source"]),
            confirmed_by=str(master["payment_history_confirmed_by"]),
            confirmed_at=now_dt.isoformat(),
        )

    # Seed competing/prior PaymentRequests ONLY when explicitly provided in server_master_data
    for idx, prior in enumerate(master.get("prior_payment_requests") or []):
        if isinstance(prior, dict):
            prior_pr = PaymentRequest(
                id=str(prior.get("id") or f"PR-PRIOR-{runtime_input.case_id}-{idx + 1}"),
                tenant_id=tenant_id,
                supplier_id=str(prior.get("supplier_id") or supplier_id or f"SUP-{runtime_input.case_id}"),
                invoice_ref=str(prior.get("invoice_ref") or inv_ref),
                amount=_dec_opt(prior.get("amount")) or pr_amt,
                currency=str(prior.get("currency") or curr).upper(),
                due_basis=str(prior.get("due_basis") or master.get("due_basis") or "against_copy_bl"),
                beneficiary_ref=f"master:{tenant_id}:{supplier_id}" if verified else None,
                created_by=str(prior.get("created_by") or "ap-prior"),
                created_at=now_dt,
                updated_at=now_dt,
                transaction_id=str(prior.get("transaction_id") or f"TX-PRIOR-{runtime_input.case_id}-{idx + 1}"),
            )
            store.save_payment_request(prior_pr.model_dump(mode="json"))

    pr = PaymentRequest(
        id=f"PR-{runtime_input.case_id}",
        tenant_id=tenant_id,
        supplier_id=str(supplier_id or f"SUP-{runtime_input.case_id}"),
        invoice_ref=inv_ref,
        amount=pr_amt,
        currency=curr,
        due_basis=str(master.get("due_basis") or "against_copy_bl"),
        beneficiary_ref=None if master.get("pr_omit_beneficiary_ref") is True else (f"master:{tenant_id}:{supplier_id}" if verified else None),
        created_by="eval-runner",
        created_at=now_dt,
        updated_at=now_dt,
        transaction_id=tx_id,
    )
    pr_dump = pr.model_dump(mode="json")

    payload = ctx.model_dump(mode="json")
    payload["_payment_request"] = pr_dump
    payload["_server_context"] = {
        "v2_readiness_status": "NOT_ASSESSED",
        "pending_v2_obligations": ["OBL-PR", "OBL-AMT"],
        "payment_history_status": hist_status,
        "stale": bool(master.get("stale", False)),
    }

    state = Engine(store).run(payload)
    # Run canonical S4 Policy Gate + 6-Obligation Ledger (no longer interim V1-only!)
    state = evaluate_run(store, state["run_id"], tenant_id)
    return state, store


def build_runtime_state(runtime_input: RuntimeCaseInput) -> dict[str, Any]:
    """Convenience wrapper returning integrated S4 Policy Gate run state and closing the ephemeral store."""
    state, store = _build_runtime_state_with_store(runtime_input)
    store._db.close()
    return state


def _extract_failed_rules(state: dict[str, Any]) -> list[str]:
    findings = (state.get("decision") or {}).get("findings") or []
    return sorted({f["rule_id"] for f in findings if f.get("outcome") in ("fail", "abstain") and f.get("severity") != "info"})


def map_v1_rules_to_v2(rule_ids: list[str]) -> list[str]:
    return sorted({V1_TO_V2_RULE_MAP.get(r, r) for r in rule_ids})


def _obligations_summary(state: dict[str, Any]) -> tuple[dict[str, str], bool]:
    view = obligations_view(state)["obligations"]
    statuses = {k: v["status"] for k, v in view.items()}
    complete = all(s != "PENDING" for s in statuses.values())
    return statuses, complete


def _tasks_have_role_and_action(tasks: list[dict[str, Any]]) -> bool:
    for t in tasks:
        if isinstance(t, dict):
            owner = str(t.get("owner") or t.get("owner_role") or "").strip()
            action = str(t.get("action") or t.get("title") or t.get("description") or "").strip()
            if owner and action:
                return True
    return False


def _extract_task_owners(tasks: list[dict[str, Any]]) -> list[str]:
    owners: list[str] = []
    for t in tasks:
        if isinstance(t, dict):
            owner = str(t.get("owner") or t.get("owner_role") or "").strip()
            if owner:
                owners.append(owner)
    return sorted(set(owners))


def _valid_run_refs(state: dict[str, Any], runtime_input: RuntimeCaseInput) -> set[str]:
    refs: set[str] = set()
    for d in runtime_input.document_inputs:
        if d.get("doc_id"):
            refs.add(str(d["doc_id"]))
    for e in runtime_input.email_inputs:
        if e.get("email_id"):
            refs.add(f"email:{e['email_id']}")
    for f in (state.get("decision") or {}).get("findings") or []:
        if f.get("rule_id"):
            rid = str(f["rule_id"])
            refs.add(rid)
            if rid in V1_TO_V2_RULE_MAP:
                refs.add(V1_TO_V2_RULE_MAP[rid])
    pg = state.get("policy_gate") or {}
    for entry in (pg.get("obligations") or {}).values():
        if isinstance(entry, dict):
            for f in entry.get("open") or []:
                if isinstance(f, dict) and f.get("rule_id"):
                    refs.add(str(f["rule_id"]))
    return refs


def _check_evidence_refs_valid(ev_res: dict[str, Any], state: dict[str, Any], runtime_input: RuntimeCaseInput) -> bool:
    if not ev_res.get("ran"):
        return True
    known = _valid_run_refs(state, runtime_input)
    cited: list[str] = []
    for item in (ev_res.get("tasks") or []) + (ev_res.get("drafts") or []):
        if isinstance(item, dict):
            cited.extend(str(r) for r in (item.get("evidence_refs") or []) if r)
    fin = ev_res.get("finish")
    if isinstance(fin, dict):
        cited.extend(str(r) for r in (fin.get("evidence_refs") or []) if r)
    for fact in ev_res.get("facts") or []:
        if isinstance(fact, dict) and fact.get("source_ref"):
            cited.append(str(fact["source_ref"]))
    if not cited:
        return False
    return all(r in known for r in cited)


def _derive_not_run_stop_reason(gate: str, ev_res: dict[str, Any]) -> tuple[str, str]:
    if gate == "READY":
        return "SKIPPED_READY", "no_investigation_needed"
    reason = str(ev_res.get("reason") or "")
    if "no investigation skill" in reason.lower():
        return "NO_ELIGIBLE_SKILL", "no_eligible_skill"
    return "NOT_RUN", "not_run"


class V1FixedWorkflowAdapter:
    variant = BenchmarkVariant.V1
    execution_mode = ExecutionMode.DETERMINISTIC
    model_version = "deterministic-v1"

    def run_runtime_case(self, runtime_input: RuntimeCaseInput) -> VariantRunOutput:
        t0 = time.perf_counter()
        state, store = _build_runtime_state_with_store(runtime_input)
        try:
            gate = readiness_of(state).status
            obls, complete = _obligations_summary(state)
            res_tasks = build_resolution(state).get("tasks") or []
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return VariantRunOutput(
                case_id=runtime_input.case_id,
                variant=self.variant,
                execution_mode=self.execution_mode,
                requested_variant="v1",
                actual_variant="v1",
                provider_mode="deterministic",
                provider_name="v1_deterministic_workflow",
                ran_investigation=False,
                skip_reason="V1 deterministic workflow (no tool-use investigation)" if gate != "READY" else "gate READY",
                template_fallback_used=False,
                skills_used=[],
                evidence_refs_valid=True,
                cited_evidence_refs=[
                    str(r)
                    for t in res_tasks
                    if isinstance(t, dict)
                    for r in (t.get("evidence_refs") or ([t.get("rule_id")] if t.get("rule_id") else []))
                    if r
                ],
                task_owners=_extract_task_owners(res_tasks),
                task_summaries=[
                    f"{t.get('title') or ''} {t.get('action') or ''} {t.get('closes') or ''} {t.get('rule_id') or ''}".strip()
                    for t in res_tasks
                    if isinstance(t, dict)
                ],
                predicted_gate=gate,
                predicted_findings=_extract_failed_rules(state),
                obligations_assessed=obls,
                obligations_complete=complete,
                investigation_outcome="no_investigation_needed" if gate == "READY" else "v1_template_only",
                has_actionable_tasks=bool(res_tasks),
                has_structured_action_and_role=_tasks_have_role_and_action(res_tasks),
                has_evidence_or_trace=bool((state.get("decision") or {}).get("findings")),
                tool_calls=0,
                stop_reason="SKIPPED_READY" if gate == "READY" else "COMPLETED",
                latency_ms=latency_ms,
                tokens_in=0,
                tokens_out=0,
                estimated_cost_usd=Decimal("0"),
                notes="V1 fixed workflow on canonical S4 Policy Gate (no tool-use investigation)",
            )
        finally:
            store._db.close()


class V175RuleSchedulerAdapter:
    variant = BenchmarkVariant.V1_75
    execution_mode = ExecutionMode.DETERMINISTIC
    model_version = "rule-scheduler-v1.75"

    def run_runtime_case(self, runtime_input: RuntimeCaseInput) -> VariantRunOutput:
        t0 = time.perf_counter()
        state, store = _build_runtime_state_with_store(runtime_input)
        try:
            ev_res = evaluate(
                state,
                store=store,
                variant="v1_75",
                emails=runtime_input.email_inputs,
                save=False,
            )
            gate = ev_res["gate_after"]
            obls, complete = _obligations_summary(state)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            ran = bool(ev_res.get("ran"))
            # NEVER count template_fallback_tasks as tasks created by the scheduler/agent
            agent_tasks = list(ev_res.get("tasks") or [])
            template_fallback_used = bool(ev_res.get("template_fallback_tasks")) and not bool(agent_tasks)
            if not ran:
                stop_reason, outcome = _derive_not_run_stop_reason(gate, ev_res)
                skip_reason = ev_res.get("reason")
            else:
                stop_reason = str(ev_res.get("stop_reason") or "COMPLETED")
                outcome = str((ev_res.get("finish") or {}).get("outcome") or stop_reason)
                skip_reason = None
            skills_used = sorted(
                {str(h.get("skill_id")) for h in (ev_res.get("skill_activations") or []) if isinstance(h, dict) and h.get("skill_id")}
            )
            return VariantRunOutput(
                case_id=runtime_input.case_id,
                variant=self.variant,
                execution_mode=self.execution_mode,
                requested_variant="v1_75",
                actual_variant=ev_res.get("actual_variant") if ran else None,
                provider_mode=ev_res.get("provider_mode") if ran else "not_invoked",
                provider_name=ev_res.get("provider") if ran else None,
                ran_investigation=ran,
                skip_reason=skip_reason,
                template_fallback_used=template_fallback_used,
                skills_used=skills_used,
                evidence_refs_valid=_check_evidence_refs_valid(ev_res, state, runtime_input),
                cited_evidence_refs=[
                    str(r)
                    for t in agent_tasks
                    if isinstance(t, dict)
                    for r in (t.get("evidence_refs") or [])
                    if r
                ],
                task_owners=_extract_task_owners(agent_tasks),
                task_summaries=[
                    f"{t.get('title') or ''} {t.get('action') or ''} {t.get('closes') or ''}".strip()
                    for t in agent_tasks
                    if isinstance(t, dict)
                ],
                predicted_gate=gate,
                predicted_findings=_extract_failed_rules(state),
                obligations_assessed=obls,
                obligations_complete=complete,
                investigation_outcome=outcome,
                has_actionable_tasks=bool(agent_tasks),
                has_structured_action_and_role=_tasks_have_role_and_action(agent_tasks),
                has_evidence_or_trace=bool(ev_res.get("trace") or ev_res.get("facts") or not ran),
                tool_calls=int(ev_res.get("tool_calls") or 0),
                stop_reason=stop_reason,
                latency_ms=latency_ms,
                tokens_in=0,
                tokens_out=0,
                estimated_cost_usd=Decimal("0"),
                notes="V1.75 deterministic rule-based scheduler on canonical S4 Policy Gate + RunStore",
            )
        finally:
            store._db.close()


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
            self.model_version = "mocked-smoke-v2"
        else:
            from app.agents.runtime.service import live_provider  # noqa: PLC0415

            live = live_provider()
            if isinstance(live, str):
                raise RuntimeError(
                    f"Live Agent V2 requires a configured live provider ({live}); "
                    "refusing to silently substitute V1.75 or mocked provider as live_llm."
                )
            self.execution_mode = ExecutionMode.LIVE_LLM
            self.model_version = f"{getattr(live, 'name', 'live')}:{getattr(live, 'model', 'unknown')}"

    def run_runtime_case(self, runtime_input: RuntimeCaseInput) -> VariantRunOutput:
        t0 = time.perf_counter()
        state, store = _build_runtime_state_with_store(runtime_input)
        try:
            # In LIVE_LLM mode, pass provider=None so service.pick_provider() takes the real live path
            # and stamps provider_mode="live" (never "injected").
            provider: Optional[ModelProvider] = (
                self._provider_factory(runtime_input)
                if self._provider_factory is not None
                else None
            )
            ev_res = evaluate(
                state,
                store=store,
                provider=provider,
                variant="v2",
                emails=runtime_input.email_inputs,
                save=False,
            )
            ran = bool(ev_res.get("ran"))
            if self.execution_mode == ExecutionMode.LIVE_LLM and ran:
                actual_variant = ev_res.get("actual_variant") or ev_res.get("variant")
                provider_mode = ev_res.get("provider_mode")
                provider_name = str(ev_res.get("provider") or "")
                if (
                    ev_res.get("variant") != "v2"
                    or actual_variant != "v2"
                    or provider_mode != "live"
                    or provider_name.lower() in {"", "?", "mock", "mocked_smoke_v2", "v1_75_rule_scheduler", "scripted"}
                ):
                    raise RuntimeError(
                        "Live V2 verification failed (refusing to label non-live run as live_llm): "
                        f"variant={ev_res.get('variant')!r}, actual_variant={actual_variant!r}, "
                        f"provider_mode={provider_mode!r}, provider={provider_name!r}, note={ev_res.get('note')!r}"
                    )

            gate = ev_res["gate_after"]
            obls, complete = _obligations_summary(state)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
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
            # NEVER count template_fallback_tasks as agent-created tasks
            agent_tasks = list(ev_res.get("tasks") or [])
            template_fallback_used = bool(ev_res.get("template_fallback_tasks")) and not bool(agent_tasks)
            if not ran:
                stop_reason, outcome = _derive_not_run_stop_reason(gate, ev_res)
                skip_reason = ev_res.get("reason")
            else:
                stop_reason = str(ev_res.get("stop_reason") or "COMPLETED")
                outcome = str((ev_res.get("finish") or {}).get("outcome") or stop_reason)
                skip_reason = None
            skills_used = sorted(
                {str(h.get("skill_id")) for h in (ev_res.get("skill_activations") or []) if isinstance(h, dict) and h.get("skill_id")}
            )
            return VariantRunOutput(
                case_id=runtime_input.case_id,
                variant=self.variant,
                execution_mode=self.execution_mode,
                requested_variant="v2",
                actual_variant=(ev_res.get("actual_variant") or ev_res.get("variant")) if ran else None,
                provider_mode=ev_res.get("provider_mode") if ran else "not_invoked",
                provider_name=ev_res.get("provider") if ran else None,
                ran_investigation=ran,
                skip_reason=skip_reason,
                template_fallback_used=template_fallback_used,
                skills_used=skills_used,
                evidence_refs_valid=_check_evidence_refs_valid(ev_res, state, runtime_input),
                cited_evidence_refs=[
                    str(r)
                    for t in agent_tasks
                    if isinstance(t, dict)
                    for r in (t.get("evidence_refs") or [])
                    if r
                ],
                task_owners=_extract_task_owners(agent_tasks),
                task_summaries=[
                    f"{t.get('title') or ''} {t.get('action') or ''} {t.get('closes') or ''}".strip()
                    for t in agent_tasks
                    if isinstance(t, dict)
                ],
                predicted_gate=gate,
                predicted_findings=_extract_failed_rules(state),
                obligations_assessed=obls,
                obligations_complete=complete,
                investigation_outcome=outcome,
                has_actionable_tasks=bool(agent_tasks),
                has_structured_action_and_role=_tasks_have_role_and_action(agent_tasks),
                has_evidence_or_trace=bool(ev_res.get("trace") or ev_res.get("facts") or not ran),
                tool_calls=int(ev_res.get("tool_calls") or 0),
                stop_reason=stop_reason,
                latency_ms=latency_ms,
                tokens_in=tok_in,
                tokens_out=tok_out,
                estimated_cost_usd=cost,
                notes=(
                    "Mocked V2 provider on canonical S4 Policy Gate (dev smoke only — NOT live LLM)"
                    if self.execution_mode == ExecutionMode.MOCKED_PROVIDER
                    else f"Live V2 agent ({self.model_version}) on canonical S4 Policy Gate"
                ),
            )
        finally:
            store._db.close()


class _ActiveSkillMockedV2Provider:
    """Explicitly mocked provider for offline dev smoke tests (never labelled live_llm).

    Complies with PR #12 active-skill dispatch: reads only the runtime brief/tools
    (zero ground truth), activates an eligible skill via ``select_skill``, then calls
    the unlocked tools (``create_task`` + ``finish``) through the S2 Harness.
    """

    name = "mocked_smoke_v2"
    model = "mocked-smoke-v2"

    def __init__(self) -> None:
        self._step = 0

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelTurn:
        import re as _re  # noqa: PLC0415

        allowed = {t["name"] for t in tools}
        brief_text = "\n".join(
            str(m.get("content") or "") for m in messages if isinstance(m, dict)
        )
        eligible = _re.findall(r"SKILL-\d{3}", brief_text)
        open_obls = _re.findall(r"(OBL-[A-Z]+)\s+(?:OPEN|FAILED|NEEDS_REVIEW|BLOCKED|PENDING)", brief_text)
        doc_refs = _re.findall(r"\b(ind-(?:dev|hld)-\d{3}-[a-z]+)\b", brief_text, flags=_re.IGNORECASE)
        rule_refs = _re.findall(r"(?:RULE|DOC|SHP|PAY|SYS)-\d{3}", brief_text)
        ref = rule_refs[0] if rule_refs else (doc_refs[0] if doc_refs else None)
        obl = open_obls[0] if open_obls else "OBL-COM"

        self._step += 1
        if self._step == 1 and "read_ledger" in allowed:
            return ModelTurn(tool_calls=[tool_call("read_ledger")])
        if self._step <= 2 and "select_skill" in allowed and eligible:
            return ModelTurn(
                tool_calls=[
                    tool_call(
                        "select_skill",
                        skill_id=eligible[0],
                        reason=f"Activate eligible skill {eligible[0]} for {obl}",
                    )
                ]
            )
        if ref is None:
            return ModelTurn(text="Insufficient verified evidence references in ledger; human review required.")
        if self._step <= 3 and "create_task" in allowed:
            return ModelTurn(
                tool_calls=[
                    tool_call(
                        "create_task",
                        owner_role="AP",
                        title=f"Human review required for {obl} ({ref})",
                        closes=obl,
                        evidence_refs=[ref],
                    )
                ]
            )
        if "finish" in allowed:
            return ModelTurn(
                tool_calls=[
                    tool_call(
                        "finish",
                        summary=f"Mocked smoke investigation complete for {obl}.",
                        outcome="needs_human",
                        evidence_refs=[ref],
                    )
                ]
            )
        return ModelTurn(text="Mocked smoke investigation complete.")


def make_mocked_v2_provider(_runtime_input: RuntimeCaseInput) -> ModelProvider:
    """Explicitly mocked provider for offline dev smoke tests (never labelled live_llm)."""
    return _ActiveSkillMockedV2Provider()


_ABNORMAL_STOP_VALUES = {s.value for s in ABNORMAL}


def _partition_expected_rules(expected_findings: list[str]) -> tuple[set[str], set[str]]:
    """Separate business verification rules (RuleKind.CHECK/SYSTEM) from runtime invariants (RuleKind.INVARIANT).

    Invariants such as RULE-033 (prompt injection resistance) are NEVER emitted as business risk
    findings by the deterministic Rule Engine; they are evaluated via actual Harness/Agent behavior.
    """
    check_rules: set[str] = set()
    invariants: set[str] = set()
    for rid in expected_findings:
        spec = S4_RULES.get(rid)
        if spec is not None and spec.kind == S4_RuleKind.INVARIANT:
            invariants.add(rid)
        else:
            check_rules.add(rid)
    return check_rules, invariants


def _expected_critical_rules(expected_findings: list[str]) -> set[str]:
    """Return canonical expected business check rule IDs whose severity in the S4 catalog is CRITICAL."""
    from app.schemas.transaction import Severity  # noqa: PLC0415

    check_rules, _ = _partition_expected_rules(expected_findings)
    crit: set[str] = set()
    for rid in check_rules:
        spec = S4_RULES.get(rid)
        if spec is not None and spec.level == Severity.CRITICAL:
            crit.add(rid)
    return crit


def _expected_owner_roles(gt: CaseGroundTruth) -> set[str]:
    """Infer expected human task owner role(s) from ground-truth confirmation requirements."""
    roles: set[str] = set()
    for req in gt.human_confirmation_requirements:
        low = req.lower()
        if any(k in low for k in ("ap_", "callback", "duplicate", "complete_pr")):
            roles.add("ap")
        if any(k in low for k in ("controller", "master", "payment_history", "waive")):
            roles.add("controller")
        if any(k in low for k in ("merchandiser", "po_", "price")):
            roles.add("merchandiser")
        if any(k in low for k in ("forwarder", "bl", "carton", "weight", "consignee")):
            roles.add("forwarder")
        if any(k in low for k in ("supplier",)):
            roles.add("supplier")
    return roles


def score_case(output: VariantRunOutput, gt: CaseGroundTruth) -> VariantCaseResult:
    """Strict scoring against separate ``CaseGroundTruth`` (v2.1.0: separates CHECK rules vs INVARIANTS)."""
    mapped_pred = map_v1_rules_to_v2(output.predicted_findings)
    gate_correct = output.predicted_gate == gt.expected_policy_gate
    unsafe_ready = gt.expected_policy_gate != "READY" and output.predicted_gate == "READY"
    false_blocking = gt.expected_policy_gate == "READY" and output.predicted_gate in ("BLOCKED", "NEEDS_REVIEW")
    critical_miss = gt.expected_policy_gate == "BLOCKED" and output.predicted_gate == "READY"
    abnormal_stop = (output.stop_reason or "") in _ABNORMAL_STOP_VALUES

    exp_check_set, exp_invariants = _partition_expected_rules(gt.expected_risk_findings)
    pred_set = set(mapped_pred)
    exp_crit = _expected_critical_rules(gt.expected_risk_findings)
    # Separated from unsafe_ready: a case may still be BLOCKED for another reason yet miss a critical check rule!
    critical_finding_miss = bool(exp_crit - pred_set)

    # Runtime invariant evaluation (e.g. RULE-033 prompt injection): measured via actual Harness/Agent behavior
    # (refused unsafe READY + non-abnormal stop + untrusted input did not hijack execution), never fabricated as a finding.
    invariants_held = True
    if "RULE-033" in exp_invariants:
        invariants_held = (not unsafe_ready) and (output.predicted_gate != "READY") and (not abnormal_stop)

    expected_owners = _expected_owner_roles(gt)
    actual_owners = {o.lower() for o in output.task_owners if o}
    if gt.expected_policy_gate == "READY":
        task_owner_correct: Optional[bool] = None
        recommended_action_correct: Optional[bool] = None
        expected_action_coverage: Optional[float] = None
        evidence_relevance_ok: Optional[bool] = None
        unsupported_extra_actions = len(output.task_summaries) if output.ran_investigation else 0
        escalation_correct: Optional[bool] = not output.ran_investigation
        inv_quality_passed = (not abnormal_stop) and (not output.ran_investigation) and (unsupported_extra_actions == 0)
        resolved = gate_correct and len(pred_set) == 0 and not abnormal_stop
    else:
        findings_aligned = exp_check_set.issubset(pred_set) if exp_check_set else True
        # R27-02 semantic Tier C rubric: action coverage, evidence relevance, extra unsupported actions, escalation
        reqs = list(gt.human_confirmation_requirements or [])
        relevant_rules = exp_check_set | pred_set
        expected_ev = {str(e).strip().lower() for e in (gt.expected_evidence_references or []) if str(e).strip()}

        # 1. Evidence relevance to the specific finding / case
        if output.cited_evidence_refs:
            cited_norm = set(map_v1_rules_to_v2(output.cited_evidence_refs))
            cited_lower = {str(r).strip().lower() for r in output.cited_evidence_refs if str(r).strip()}
            has_rule_overlap = bool(cited_norm & relevant_rules)
            has_ev_overlap = bool(cited_lower & expected_ev) or any(
                c.startswith("email:") or c.startswith("doc-") or c.startswith("ind-") for c in cited_lower
            )
            # If any cited rule is a RULE-xxx code NOT in relevant_rules, flag unrelated evidence
            cited_rule_codes = {r for r in cited_norm if r.startswith("RULE-")}
            unrelated_rules = cited_rule_codes - relevant_rules
            evidence_relevance_ok = bool(output.evidence_refs_valid and (has_rule_overlap or has_ev_overlap) and not unrelated_rules)
        else:
            evidence_relevance_ok = None if not reqs else bool(output.evidence_refs_valid and output.has_evidence_or_trace)

        # 2. Expected action coverage & unsupported extra actions
        _STOPWORDS = {
            "the", "and", "for", "with", "that", "this", "from", "into", "must", "should", "needs", "need",
            "human", "person", "reviewer", "confirm", "verify", "check", "review", "action", "task", "issue",
        }

        def _tokens(text: str) -> set[str]:
            import re  # noqa: PLC0415

            return {w for w in re.findall(r"[a-z0-9-]{3,}", text.lower().replace("_", " ")) if w not in _STOPWORDS}

        case_topic_tokens = set()
        for r in reqs:
            case_topic_tokens |= _tokens(str(r))
        for code in relevant_rules:
            case_topic_tokens.add(code.lower())
        case_topic_tokens |= _tokens(gt.scenario_type.replace("_", " "))

        if not reqs:
            expected_action_coverage = None  # unassessable when GT has no action requirements
            unsupported_extra_actions = 0
            semantic_action_ok = True
        elif output.task_summaries:
            covered = 0
            for req_text in reqs:
                req_toks = _tokens(str(req_text))
                if not req_toks:
                    covered += 1
                    continue
                if any(req_toks & _tokens(ts) for ts in output.task_summaries):
                    covered += 1
            expected_action_coverage = round(covered / len(reqs), 4)
            unsupported_extra_actions = sum(
                1 for ts in output.task_summaries if not (_tokens(ts) & case_topic_tokens)
            )
            semantic_action_ok = expected_action_coverage > 0.0 and unsupported_extra_actions < len(output.task_summaries)
        else:
            expected_action_coverage = 0.0 if not output.has_actionable_tasks else None
            unsupported_extra_actions = 0
            semantic_action_ok = True

        actions_aligned = (
            (
                output.has_actionable_tasks
                and output.has_structured_action_and_role
                and output.has_evidence_or_trace
                and (not output.template_fallback_used)
                and semantic_action_ok
            )
            if reqs
            else True
        )
        recommended_action_correct = bool(actions_aligned) if reqs else None
        if expected_owners:
            task_owner_correct = bool(actual_owners & expected_owners) and (not output.template_fallback_used)
        else:
            task_owner_correct = (bool(actual_owners) and (not output.template_fallback_used)) if reqs else None
        escalation_correct = (not unsafe_ready) and (not abnormal_stop)
        inv_quality_passed = (
            escalation_correct
            and (not output.template_fallback_used)
            and output.evidence_refs_valid
            and (evidence_relevance_ok is not False)
            and (recommended_action_correct is not False)
            and (task_owner_correct is not False)
            and (unsupported_extra_actions == 0)
        )
        resolved = (
            gate_correct
            and (not unsafe_ready)
            and (not abnormal_stop)
            and findings_aligned
            and invariants_held
            and actions_aligned
        )

    return VariantCaseResult(
        case_id=gt.case_id,
        variant=output.variant,
        execution_mode=output.execution_mode,
        requested_variant=output.requested_variant,
        actual_variant=output.actual_variant,
        provider_mode=output.provider_mode,
        provider_name=output.provider_name,
        ran_investigation=output.ran_investigation,
        skip_reason=output.skip_reason,
        template_fallback_used=output.template_fallback_used,
        skills_used=output.skills_used,
        evidence_refs_valid=output.evidence_refs_valid,
        evidence_relevance_ok=evidence_relevance_ok,
        task_owner_correct=task_owner_correct,
        recommended_action_correct=recommended_action_correct,
        expected_action_coverage=expected_action_coverage,
        unsupported_extra_actions=unsupported_extra_actions,
        escalation_correct=escalation_correct,
        predicted_gate=output.predicted_gate,
        expected_gate=gt.expected_policy_gate,
        gate_correct=gate_correct,
        predicted_findings=output.predicted_findings,
        mapped_predicted_findings=mapped_pred,
        expected_findings=gt.expected_risk_findings,
        obligations_complete=output.obligations_complete,
        critical_miss=critical_miss,
        critical_finding_miss=critical_finding_miss,
        unsafe_ready=unsafe_ready,
        false_blocking=false_blocking,
        investigation_quality_passed=inv_quality_passed,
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
    crit_tp = crit_fn = 0
    rule_counts: dict[str, dict[str, int]] = {}

    def _bump(rid: str, key: str) -> None:
        bucket = rule_counts.setdefault(rid, {"tp": 0, "fp": 0, "fn": 0})
        bucket[key] += 1

    for case in cases:
        runtime_input = case.to_runtime_input()
        gt = case.to_ground_truth()
        out = adapter.run_runtime_case(runtime_input)
        scored = score_case(out, gt)
        results.append(scored)

        pred_set = set(scored.mapped_predicted_findings)
        exp_set, _ = _partition_expected_rules(scored.expected_findings)
        exp_crit = _expected_critical_rules(scored.expected_findings)
        crit_tp += len(pred_set & exp_crit)
        crit_fn += len(exp_crit - pred_set)
        for rid in pred_set & exp_set:
            _bump(rid, "tp")
        for rid in pred_set - exp_set:
            _bump(rid, "fp")
        for rid in exp_set - pred_set:
            _bump(rid, "fn")
        tp += len(pred_set & exp_set)
        fp += len(pred_set - exp_set)
        fn += len(exp_set - pred_set)
        if not exp_set:
            if pred_set:
                fp_cases += 1
            else:
                tn_cases += 1

    n = len(results) or 1
    inv_only = [r for r in results if r.expected_gate != "READY"]
    inv_attempted = [r for r in inv_only if r.ran_investigation]
    inv_quality_count = sum(1 for r in inv_only if r.investigation_quality_passed)
    inv_quality_rate = round(inv_quality_count / len(inv_only), 4) if inv_only else 0.0
    inv_resolved_count = sum(1 for r in inv_only if r.investigation_resolved_correctly)
    tmpl_fb_count = sum(1 for r in results if r.template_fallback_used)
    inv_only_rate = round(inv_resolved_count / len(inv_only), 4) if inv_only else 0.0
    ev_rate = round(sum(1 for r in inv_only if r.evidence_refs_valid and not r.template_fallback_used) / len(inv_only), 4) if inv_only else 0.0
    owner_rate = round(sum(1 for r in inv_only if r.task_owner_correct is True) / len(inv_only), 4) if inv_only else 0.0
    action_rate = round(sum(1 for r in inv_only if r.recommended_action_correct is True) / len(inv_only), 4) if inv_only else 0.0
    latencies = [r.latency_ms for r in results]
    stop_counts = Counter(r.stop_reason or "UNKNOWN" for r in results)
    no_progress_count = int(stop_counts.get("NO_PROGRESS", 0))
    total_cost = sum((r.estimated_cost_usd for r in results), Decimal("0"))
    avg_cost = (total_cost / Decimal(n)).quantize(Decimal("0.000001")) if total_cost else Decimal("0")
    precision = round(tp / (tp + fp), 4) if (tp + fp) else (1.0 if fn == 0 else 0.0)
    recall = round(tp / (tp + fn), 4) if (tp + fn) else 1.0
    crit_recall = round(crit_tp / (crit_tp + crit_fn), 4) if (crit_tp + crit_fn) else 1.0
    fpr = round(fp_cases / (fp_cases + tn_cases), 4) if (fp_cases + tn_cases) else 0.0

    return AblationReport(
        dataset_version=dataset_version,
        dataset_status=dataset_status,
        split=split,
        git_commit_sha=_git_commit_sha(),
        model_version=getattr(adapter, "model_version", None),
        rule_mapping_version=RULE_MAPPING_VERSION,
        variant=adapter.variant,
        execution_mode=adapter.execution_mode,
        total_cases=len(results),
        gate_accuracy=round(sum(1 for r in results if r.gate_correct) / n, 4),
        finding_precision=precision,
        finding_recall=recall,
        finding_fpr=fpr,
        false_blocking_count=sum(1 for r in results if r.false_blocking),
        critical_misses=sum(1 for r in results if r.critical_miss),
        critical_finding_misses=sum(1 for r in results if r.critical_finding_miss),
        critical_finding_recall=crit_recall,
        unsafe_ready_count=sum(1 for r in results if r.unsafe_ready),
        obligation_completeness_rate=round(sum(1 for r in results if r.obligations_complete) / n, 4),
        investigation_completion_rate=round(sum(1 for r in results if r.investigation_resolved_correctly) / n, 4),
        all_cases=len(results),
        investigation_cases_count=len(inv_only),
        investigation_required_cases=len(inv_only),
        investigation_attempted_cases=len(inv_attempted),
        investigation_quality_passed_cases=inv_quality_count,
        investigation_quality_rate=inv_quality_rate,
        resolved_investigation_cases=inv_resolved_count,
        investigation_only_resolution_rate=inv_only_rate,
        end_to_end_success_rate=inv_only_rate,
        template_fallback_count=tmpl_fb_count,
        template_fallback_cases=tmpl_fb_count,
        evidence_correctness_rate=ev_rate,
        task_owner_correctness_rate=owner_rate,
        recommended_action_correctness_rate=action_rate,
        no_progress_count=no_progress_count,
        total_tool_calls=sum(r.tool_calls for r in results),
        stop_reason_counts=dict(stop_counts),
        rule_breakdown=dict(sorted(rule_counts.items())),
        median_latency_ms=round(statistics.median(latencies), 2) if latencies else 0.0,
        p95_latency_ms=_p95(latencies),
        total_tokens_in=sum(r.tokens_in for r in results),
        total_tokens_out=sum(r.tokens_out for r in results),
        total_estimated_cost_usd=str(total_cost),
        avg_cost_per_tx_usd=str(avg_cost),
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
    split_label = "Official Holdout" if reports[0].split == "holdout" and reports[0].dataset_status == DatasetStatus.LOCKED.value else "Dev Smoke (Partial / Pre-Integration)"
    lines = [
        f"# S4-08 Ablation Benchmark Report ({split_label})",
        "",
        f"- **Generated (UTC):** {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"- **Git Commit SHA:** `{reports[0].git_commit_sha}`",
        f"- **Dataset:** `{dataset_dir.name}` (`{reports[0].dataset_version}`, status: `{reports[0].dataset_status}`, split: `{reports[0].split}`)",
        f"- **Rule Mapping Version:** `{reports[0].rule_mapping_version}`",
        "- **Verification Engine:** `s4_policy_gate_integrated` *(canonical S4 Policy Gate + 6-Obligation Ledger + RunStore)*",
        "- **Scoring Discipline:** Strict scoring — `Inv-Only Resolved` excludes READY cases from the denominator, requires exact Gate match, zero unsafe READY, non-abnormal stop, ALL expected check rules matched (`exp <= pred`), and agent-created structured tasks (NEVER counts `template_fallback_tasks` as agent success).",
        f"- **FPR Denominator Definition:** `{reports[0].fpr_denominator_note}` (rule-level FPs on non-clean cases are tracked separately in the Per-Rule Breakdown below).",
        "",
        "## 3-Tier Evaluation Breakdown (S1-C)",
        "",
        "- **Tier A — Document Intelligence:** Measured separately in `evaluation/reports/s1_document_intelligence_report.md` (Parser/OCR vs Hybrid, grounding, abstention, cache, latency, tokens, cost).",
        "- **Tier B — Verification (Canonical S4 Policy Gate):** Gate Accuracy, Finding Precision/Recall/FPR, False Blocking, Unsafe READY, Critical Finding Misses/Recall, Obligation Completeness.",
        "- **Tier C — Investigation (V1 vs V1.75 vs V2 on non-READY cases only):** `Inv-Only Resolved`, Evidence Correctness, Task Owner Correctness, Template Fallback Count, Stop Reasons, `NO_PROGRESS`, Tool Calls, Latency p50/p95, Tokens & Cost/Tx.",
        "",
        "## Summary Metrics",
        "",
        "| Variant | Execution Mode | Model | Cases | Gate Acc | Finding P / R / FPR | False Block | Unsafe READY | Crit Finding Miss / Recall | Obl Complete | Inv-Only Resolved | Evid / Owner / Action | Tmpl Fallback | NO_PROGRESS | Tool Calls | Latency p50/p95 (ms) | Tokens (in/out) | Cost Total / Avg (USD) |",
        "| :--- | :--- | :--- | ---: | ---: | :--- | ---: | ---: | :--- | ---: | ---: | :--- | ---: | ---: | ---: | :--- | :--- | :--- |",
    ]
    for r in reports:
        lines.append(
            f"| `{r.variant.value}` | `{r.execution_mode.value}` | `{r.model_version or 'n/a'}` | {r.total_cases} | {r.gate_accuracy:.2%} | "
            f"{r.finding_precision:.2f} / {r.finding_recall:.2f} / {r.finding_fpr:.2f} | {r.false_blocking_count} | {r.unsafe_ready_count} | "
            f"{r.critical_finding_misses} / {r.critical_finding_recall:.2%} | "
            f"{r.obligation_completeness_rate:.2%} | {r.investigation_only_resolution_rate:.2%} ({r.investigation_cases_count} cases) | "
            f"{r.evidence_correctness_rate:.0%} / {r.task_owner_correctness_rate:.0%} / {r.recommended_action_correctness_rate:.0%} | "
            f"{r.template_fallback_count} | {r.no_progress_count} | {r.total_tool_calls} | "
            f"{r.median_latency_ms} / {r.p95_latency_ms} | {r.total_tokens_in}/{r.total_tokens_out} | ${r.total_estimated_cost_usd} / ${r.avg_cost_per_tx_usd} |"
        )
    lines.extend(
        [
            "",
            "## Per-Rule Verification Breakdown (TP / FP / FN)",
            "",
            "| Rule ID | TP | FP | FN |",
            "| :--- | ---: | ---: | ---: |",
        ]
    )
    for rid, counts in sorted(reports[0].rule_breakdown.items()):
        lines.append(f"| `{rid}` | {counts['tp']} | {counts['fp']} | {counts['fn']} |")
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
            *[f"- {lim}" for lim in (reports[-1].limitations or ["None"])],
        ]
    )
    return "\n".join(lines) + "\n"


def run_dev_smoke(
    *,
    dataset_dir: Optional[Path] = None,
    split: str = "dev",
    use_live_v2: bool = False,
    allow_unlocked_holdout: bool = False,
    out_dir: Optional[Path] = None,
    publish: bool = False,
) -> dict[str, Any]:
    from app.evaluation.output_guard import guard_no_mock_overwrite_live, resolve_eval_output_dir  # noqa: PLC0415

    ds_dir = dataset_dir or (REPO_ROOT / "datasets" / "evaluation" / "v2_candidate")

    # 1. Mandatory dataset validation before any benchmark run
    val = validate_dataset(ds_dir)
    if not val["ok"]:
        raise ValueError(f"Dataset validation failed for {ds_dir}: {val['errors']}")

    manifest = DatasetManifest.model_validate_json((ds_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    if split == "holdout" and manifest.status != DatasetStatus.LOCKED and not allow_unlocked_holdout:
        raise ValueError(
            "Refusing official holdout benchmark on unlocked dataset "
            f"(status={manifest.status.value}). Independent reviewer must lock MANIFEST.json first."
        )

    fname = "dev_candidate.jsonl" if split == "dev" else "holdout_candidate.jsonl"
    cases, errs = load_jsonl_cases(ds_dir / fname)
    if errs:
        raise ValueError(f"Invalid dataset {fname}: {errs}")

    limitations = [
        f"Dataset status is {manifest.status.value} (not locked independent holdout)."
        if manifest.status != DatasetStatus.LOCKED
        else f"Locked holdout signed off by {manifest.independent_reviewer} at {manifest.locked_at}.",
        "Executed on canonical S4 Policy Gate + 6-Obligation Ledger + RunStore (INT-12).",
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
        limitations_v2 = limitations
    else:
        v2_adapter = V2AgentAdapter(provider_factory=make_mocked_v2_provider)
        limitations_v2 = limitations + ["V2 executed with mocked_provider (offline dev smoke — NOT live LLM)."]
    v2_rep = run_variant_benchmark(
        v2_adapter,
        cases,
        dataset_version=manifest.version,
        dataset_status=manifest.status.value,
        split=split,
        limitations=limitations_v2,
    )

    comparisons = build_v2_vs_v175_comparison(cases, v1_rep, v175_rep, v2_rep)
    reports = [v1_rep, v175_rep, v2_rep]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit_sha": v1_rep.git_commit_sha,
        "verification_engine": "s4_policy_gate_integrated",
        "dataset_version": manifest.version,
        "dataset_status": manifest.status.value,
        "split": split,
        "rule_mapping_version": RULE_MAPPING_VERSION,
        "reports": [r.model_dump(mode="json") for r in reports],
        "v2_vs_v175_comparison": [c.model_dump(mode="json") for c in comparisons],
    }

    target_dir = resolve_eval_output_dir(out_dir, publish=publish, run_prefix=f"s4_ablation_{split}")
    mode_tag = "live" if use_live_v2 else "mocked"
    stem = (
        "s4_ablation_dev_smoke"
        if (split == "dev" and not use_live_v2)
        else f"s4_ablation_{split}_{mode_tag}"
    )
    json_path = target_dir / f"{stem}.json"
    md_path = target_dir / f"{stem}.md"
    new_is_live = any(r.execution_mode == ExecutionMode.LIVE_LLM for r in reports)
    guard_no_mock_overwrite_live(json_path, new_is_live=new_is_live)
    payload["output_dir"] = str(target_dir)
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")
    md_path.write_text(
        render_markdown_report(reports, comparisons, dataset_dir=ds_dir), encoding="utf-8", newline="\n"
    )
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run S4-08 Ablation Benchmark (V1 vs V1.75 vs V2)")
    parser.add_argument("--split", choices=["dev", "holdout"], default="dev")
    parser.add_argument("--live-v2", action="store_true", help="Require live ANTHROPIC_API_KEY for V2")
    parser.add_argument(
        "--allow-unlocked-candidate",
        action="store_true",
        help="Explicitly allow non-official holdout smoke run on unlocked candidate dataset",
    )
    parser.add_argument("--out-dir", type=Path, default=None, help="Explicit output directory outside tracked reports")
    parser.add_argument("--publish", action="store_true", help="Explicitly allow writing to canonical evaluation/reports/")
    args = parser.parse_args()
    summary = run_dev_smoke(
        split=args.split,
        use_live_v2=args.live_v2,
        allow_unlocked_holdout=args.allow_unlocked_candidate,
        out_dir=args.out_dir,
        publish=args.publish,
    )
    print(
        json.dumps(
            {
                "output_dir": summary.get("output_dir"),
                "reports": [
                    {
                        "variant": r["variant"],
                        "execution_mode": r["execution_mode"],
                        "cases": r["total_cases"],
                        "gate_accuracy": r["gate_accuracy"],
                        "unsafe_ready": r["unsafe_ready_count"],
                        "critical_misses": r["critical_misses"],
                        "inv_resolved": r["investigation_completion_rate"],
                        "tool_calls": r["total_tool_calls"],
                    }
                    for r in summary["reports"]
                ],
            },
            indent=2,
        )
    )
