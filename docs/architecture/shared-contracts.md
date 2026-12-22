# TradeGuard AI — Shared Contracts & Policy Decision Register

**Version:** `v2-final-release-candidate` · **Date:** 2026-12-22  
**Owners:** S1 (An — Schemas & Domain), S2 (Hiệp — Harness & API), S3 (Thành — Agent Runtime & Tools), S4 (Hợp — Engines & Policies)

---

## 1. Canonical Shared Contracts (Single Source of Truth)

| Contract | Canonical Location | Owner | Consumers | Key Invariants |
| :--- | :--- | :---: | :--- | :--- |
| **V1 Transaction & Findings** | `apps/backend/app/schemas/transaction.py` | S1 | V1 Engine, V1 Benchmark (`N=68`), Legacy API | Backward-compatible until V1 is explicitly retired |
| **V2 Payment Request & Snapshot** | `apps/backend/app/schemas/v2_contracts.py` | S1 | S1 Domain, S2 API/Store, S4 Policy Gate | Hash-bound to doc versions, master data, payment history, competing PRs, confirmed facts, policy version |
| **HumanConfirmedFact** | `apps/backend/app/domain/confirmed_facts.py` | S1 | S2 `/confirm-trusted-data`, S4 Gate | Requires tenant, run, doc_id/revision, subject, server-verified evidence source, authorized role; never mutates original docs or bank master |
| **Canonical Rule & Evidence Refs** | `apps/backend/app/policies/rule_refs.py` (`canonical`, `reported_rules`, `resolve_citation`) | S4 | S2 `harness/dispatch.py`, S3 `tools/registry/case_tools.py`, S1 `evaluation/s4_ablation_runner.py` | Only rules reported as findings in the current run are valid finding citations; rejects `PASSED`, `NOT_APPLICABLE`, `PENDING`, `unknown_rule`, and fabricated regex codes |
| **Six-Obligation Ledger & Gate** | `apps/backend/app/policies/ledger.py`, `gate.py`, `readiness.py`, `ledger_view.py` | S4 | S2 API/UI, S3 `gate_bridge.py`, S1 Evaluation | 100% LLM-free; readiness enum strictly `NOT_ASSESSED`, `NEEDS_REVIEW`, `BLOCKED`, `READY`; Critical ABSTAIN/FAIL always yields `BLOCKED` |
| **Stop Reasons & Harness Protocols** | `apps/backend/app/harness/stop_reasons.py`, `protocols.py`, `budget.py` | S2 | S3 `agent_loop.py` & `service.py`, S4 `gate.py`, S1 Evaluation | Unified enum (`COMPLETED`, `WAITING_HUMAN`, `WAITING_EXTERNAL`, `BUDGET_EXHAUSTED`, `NO_PROGRESS`, `POLICY_DENIED`, `SYSTEM_FAILURE`) |
| **ExecutionContext & ToolResult** | `apps/backend/app/agents/runtime/context.py`, `apps/backend/app/tools/registry/registry.py` | S3 | S2 `harness/dispatch.py`, S3 `service.py` | Tool allowlist dynamically scoped to active eligible skill; `BASE_TOOLS` only before `select_skill` |
| **Experience Memory L1/L2** | `apps/backend/app/memory/experience.py` | S3 | S3 `case_tools.py::recall_memory`, S2 Feedback API | Human-only write from existing feedback record, tenant+supplier scoped, bank/secret redacted, `not_evidence=True`, `revoke()` rollback |
| **Ablation Evaluation Contract** | `apps/backend/app/evaluation/ablation_interface.py` | S1 | `s4_ablation_runner.py` | Explicit separation of `requested_variant`, `actual_variant`, `execution_mode`, `all_cases`, `investigation_required_cases`, `resolved_investigation_cases`, `template_fallback_cases` |

---

## 2. Readiness Semantics Consistency Across Layers

| Readiness State | Policy Gate Meaning (`policies/gate.py`) | API / DB (`services/review.py`) | Agent Runtime (`agents/runtime/service.py`) | Frontend UI (`apps/frontend/static/payment.js`) |
| :--- | :--- | :--- | :--- | :--- |
| **`READY`** | All 6 obligations `PASSED`, 0 open findings, snapshot fresh | Approval permitted (authorized human only, hash-bound) | **Skipped** (`ran=False`, 0 LLM calls) | Green — eligible for human approval |
| **`NEEDS_REVIEW`** | No Critical fail/abstain, no missing mandatory check; Major/Minor open findings | Approval **blocked** (`not_ready`); waiver or fix required | Investigates open obligations via eligible skills | Amber — human review / waiver / correction needed |
| **`BLOCKED`** | ≥1 Critical `FAILED` or Critical `ABSTAIN` (e.g. bank mismatch, unapproved PO, unknown payment history) | Approval **blocked**; Critical cannot be waived | Investigates to gather evidence & assign owners; **never** promotes to `READY` | Red — hard block, source fix or independent verification required |
| **`NOT_ASSESSED`** | Mandatory check `PENDING` (e.g. missing B/L) or unverified V2 run | Approval **blocked** (`not_assessed`) | Investigates missing evidence & drafts external request | Gray/Blue — incomplete verification, upload required |

---

## 3. FINAL-02 Controller Policy Sign-Off Register (`INT-C07`)

All 4 remaining dev-set gate discrepancies (`IND-DEV-003`, `005`, `006`, `008`) have been verified by S4 (`docs/architecture/s4-policy-gate-handoff.md`) as **fail-closed policy design choices**, not code bugs. Ground-truth labels are preserved untouched pending formal Controller sign-off:

| Case / Rule | Expected Label (Dev) | Actual Gate / Findings | Root Cause Classification | Current Safe Default | Decision Required From Controller |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`IND-DEV-003`** (Low-confidence scan total) | `NEEDS_REVIEW` + `RULE-039` | `BLOCKED` (`RULE-011`, `RULE-025` Critical ABSTAIN) | **Policy + Tier A/B boundary:** `RULE-039` is `RuleKind.SYSTEM` (Tier A); unreadable invoice total feeds Critical rules (`RULE-011`, `025`) | Keep `BLOCKED` (fail-closed) | Confirm whether unreadable invoice total must stay `BLOCKED` or downgrade to `NEEDS_REVIEW` |
| **`IND-DEV-005`** (PO/Invoice unit price mismatch + email) | `BLOCKED` | `NEEDS_REVIEW` (`RULE-008` `MAJOR`, `RULE-010` `MAJOR`) | **Policy severity:** `RULE-008` is `MAJOR` in `catalog.py` (when total matches or `RULE-011` not triggered) | Keep `NEEDS_REVIEW`; `RULE-008` closure = `S` (source fix only) | Confirm if `RULE-008` should remain `MAJOR` or upgrade to `CRITICAL`, and whether buyer email can close `RULE-008` (`S` vs `S+X`) |
| **`IND-DEV-006`** (Quantity discrepancy) | `BLOCKED` | `NEEDS_REVIEW` (`RULE-007` `MAJOR`) | **Policy severity:** line quantity mismatch without critical total/bank breach is `MAJOR` | Keep `NEEDS_REVIEW` | Confirm whether quantity mismatch without amount breach should remain `NEEDS_REVIEW` or escalate to `BLOCKED` |
| **`IND-DEV-008`** (`UNKNOWN` payment history) | `NOT_ASSESSED` | `BLOCKED` (`RULE-025`, `RULE-036` Critical ABSTAIN) | **Policy precedence (BRD §7–8):** Critical ABSTAIN stops at Gate step 2 before `PENDING` step 3 | Keep `BLOCKED` (fail-closed) | Confirm whether unverified/unknown payment history must stay `BLOCKED` (`ABSTAIN [C]`) or map to `NOT_ASSESSED` |
| **`RULE-012`–`017`** (Shipment docs on non-shipment terms) | Applicable | `PENDING` when PL/B/L absent | **Policy applicability (`applicability.py:48`)** | Always required unless `applies_when` updated | Confirm explicit `final_bl_required` / Incoterms policy profile |

---

## 4. Boundary & Dependency Direction Notes (Verified via AST Audit — `REL-03`)

- `app/schemas/` (`stop_reasons.py`, `transaction.py`, `v2_contracts.py`) and `app/core/` (`provider_types.py`, `auth.py`, `config.py`, `redaction.py`) are **pure leaf packages** (`0` imports from higher layers).
- `app/engines/` depends **only** on `app/schemas/`.
- `app/policies/` is **100% LLM-free** and imports canonical `StopReason` from `app/schemas/stop_reasons.py` (**`REL-03A` resolved**; `app/harness/stop_reasons.py` re-exports for compatibility).
- `app/domain/` depends only on `PaymentRepositoryProtocol` in `app/domain/ports.py` — **zero** concrete imports from `app/repositories/store.py` (**`REL-03B` resolved**).
- `app/documents/extraction/hybrid.py` imports `ModelProvider`/`ProviderError` from `app/core/provider_types.py` with lazy default Anthropic resolution — **zero** top-level imports from `app/agents/` (**`REL-03C` resolved**).
