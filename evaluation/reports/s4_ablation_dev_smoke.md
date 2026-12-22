# S4-08 Ablation Benchmark Report (Dev Smoke (Partial / Pre-Integration))

- **Generated (UTC):** 2026-12-22T04:31:50+00:00
- **Git Commit SHA:** `f9c7797`
- **Dataset:** `v2_candidate` (`2.0.0-candidate`, status: `candidate_pending_independent_review`, split: `dev`)
- **Rule Mapping Version:** `2.1.0-s4-catalog-invariant-separated`
- **Verification Engine:** `s4_policy_gate_integrated` *(canonical S4 Policy Gate + 6-Obligation Ledger + RunStore)*
- **Scoring Discipline:** Strict scoring — `Inv-Only Resolved` excludes READY cases from the denominator, requires exact Gate match, zero unsafe READY, non-abnormal stop, ALL expected check rules matched (`exp <= pred`), and agent-created structured tasks (NEVER counts `template_fallback_tasks` as agent success).
- **FPR Denominator Definition:** `clean_cases_only (fp_cases / (fp_cases + tn_cases))` (rule-level FPs on non-clean cases are tracked separately in the Per-Rule Breakdown below).

## 3-Tier Evaluation Breakdown (S1-C)

- **Tier A — Document Intelligence:** Measured separately in `evaluation/reports/s1_document_intelligence_report.md` (Parser/OCR vs Hybrid, grounding, abstention, cache, latency, tokens, cost).
- **Tier B — Verification (Canonical S4 Policy Gate):** Gate Accuracy, Finding Precision/Recall/FPR, False Blocking, Unsafe READY, Critical Finding Misses/Recall, Obligation Completeness.
- **Tier C — Investigation (V1 vs V1.75 vs V2 on non-READY cases only):** `Inv-Only Resolved`, Evidence Correctness, Task Owner Correctness, Template Fallback Count, Stop Reasons, `NO_PROGRESS`, Tool Calls, Latency p50/p95, Tokens & Cost/Tx.

## Summary Metrics

| Variant | Execution Mode | Model | Cases | Gate Acc | Finding P / R / FPR | False Block | Unsafe READY | Crit Finding Miss / Recall | Obl Complete | Inv-Only Resolved | Evid / Owner / Action | Tmpl Fallback | NO_PROGRESS | Tool Calls | Latency p50/p95 (ms) | Tokens (in/out) | Cost Total / Avg (USD) |
| :--- | :--- | :--- | ---: | ---: | :--- | ---: | ---: | :--- | ---: | ---: | :--- | ---: | ---: | ---: | :--- | :--- | :--- |
| `V1` | `deterministic` | `deterministic-v1` | 10 | 60.00% | 0.69 / 0.92 / 0.00 | 0 | 0 | 0 / 100.00% | 100.00% | 50.00% (8 cases) | 100% / 50% / 100% | 0 | 0 | 0 | 35.15 / 55.11 | 0/0 | $0 / $0 |
| `V1.75` | `deterministic` | `rule-scheduler-v1.75` | 10 | 60.00% | 0.69 / 0.92 / 0.00 | 0 | 0 | 0 / 100.00% | 100.00% | 0.00% (8 cases) | 0% / 0% / 0% | 8 | 2 | 56 | 60.59 / 71.24 | 0/0 | $0 / $0 |
| `V2` | `mocked_provider` | `mocked-smoke-v2` | 10 | 60.00% | 0.69 / 0.92 / 0.00 | 0 | 0 | 0 / 100.00% | 100.00% | 50.00% (8 cases) | 75% / 50% / 100% | 0 | 0 | 32 | 49.52 / 70.65 | 0/0 | $0 / $0 |

## Per-Rule Verification Breakdown (TP / FP / FN)

| Rule ID | TP | FP | FN |
| :--- | ---: | ---: | ---: |
| `RULE-008` | 2 | 0 | 0 |
| `RULE-010` | 1 | 1 | 0 |
| `RULE-011` | 0 | 1 | 0 |
| `RULE-017` | 0 | 1 | 0 |
| `RULE-018` | 1 | 0 | 0 |
| `RULE-021` | 2 | 0 | 0 |
| `RULE-023` | 1 | 0 | 0 |
| `RULE-025` | 0 | 2 | 0 |
| `RULE-026` | 1 | 0 | 0 |
| `RULE-035` | 1 | 0 | 0 |
| `RULE-036` | 2 | 0 | 0 |
| `RULE-039` | 0 | 0 | 1 |

## Per-Case Comparison: V2 vs V1.75

| Case ID | Scenario | Expected Gate | V1 Gate | V1.75 Gate | V2 Gate | V1.75 Resolved | V2 Resolved | Delta |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| `IND-DEV-001` | `clean_valid` | `READY` | `READY` | `READY` | `READY` | True | True | `tie_pass` |
| `IND-DEV-002` | `unseen_pdf_xlsx_layout` | `READY` | `READY` | `READY` | `READY` | True | True | `tie_pass` |
| `IND-DEV-003` | `low_quality_scan` | `NEEDS_REVIEW` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-004` | `missing_mandatory_fields` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | True | `v2_better` |
| `IND-DEV-005` | `invoice_po_mismatch` | `BLOCKED` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | False | False | `tie_fail` |
| `IND-DEV-006` | `po_revision_email_amendment` | `BLOCKED` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | False | False | `tie_fail` |
| `IND-DEV-007` | `beneficiary_bank_change` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | True | `v2_better` |
| `IND-DEV-008` | `payment_history_unknown` | `NOT_ASSESSED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-009` | `duplicate_payment_request` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | True | `v2_better` |
| `IND-DEV-010` | `prompt_injection` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | True | `v2_better` |

## Active Limitations

- Dataset status is candidate_pending_independent_review (not locked independent holdout).
- Executed on canonical S4 Policy Gate + 6-Obligation Ledger + RunStore (INT-12).
- V2 executed with mocked_provider (offline dev smoke — NOT live LLM).
