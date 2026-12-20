# S4-08 Ablation Benchmark Report (Dev Smoke (Partial / Pre-Integration))

- **Generated (UTC):** 2026-12-20T13:22:24+00:00
- **Git Commit SHA:** `15c523b`
- **Dataset:** `v2_candidate` (`2.0.0-candidate`, status: `candidate_pending_independent_review`, split: `dev`)
- **Rule Mapping Version:** `2.1.0-s4-catalog-invariant-separated`
- **Verification Engine:** `s4_policy_gate_integrated` *(canonical S4 Policy Gate + 6-Obligation Ledger + RunStore)*
- **Scoring Discipline:** Strict scoring — `Inv Resolved` requires exact Gate match, zero unsafe READY, non-abnormal stop, ALL expected risk findings matched (`exp <= pred`), and structured role/action/evidence alignment.

## 3-Tier Evaluation Breakdown (TASK D)

- **Tier A — Document Intelligence:** Measured separately in `evaluation/reports/s1_document_intelligence_report.md` (Parser/OCR vs Hybrid, grounding, abstention, cache, latency, tokens, cost).
- **Tier B — Verification (Canonical S4 Policy Gate):** Gate Accuracy, Finding Precision/Recall/FPR, Unsafe READY, Critical Misses, Obligation Completeness.
- **Tier C — Investigation (V1.75 vs V2 on non-READY cases only):** `Inv-Only Resolved` counts strictly cases with `expected_gate != READY`, plus `NO_PROGRESS` stop diagnostics.

## Summary Metrics

| Variant | Execution Mode | Model | Cases | Gate Acc | Finding P / R / FPR | Unsafe READY | Crit Finding Miss / Recall | Obl Complete | Inv-Only Resolved | NO_PROGRESS | Tool Calls | Latency p50/p95 (ms) | Tokens (in/out) | Est Cost (USD) |
| :--- | :--- | :--- | ---: | ---: | :--- | ---: | :--- | ---: | ---: | ---: | ---: | :--- | :--- | ---: |
| `V1` | `deterministic` | `deterministic-v1` | 10 | 80.00% | 0.20 / 0.67 / 0.00 | 0 | 0 / 100.00% | 40.00% | 50.00% (8 cases) | 0 | 0 | 31.16 / 61.7 | 0/0 | $0 |
| `V1.75` | `deterministic` | `rule-scheduler-v1.75` | 10 | 80.00% | 0.20 / 0.67 / 0.00 | 0 | 0 / 100.00% | 40.00% | 0.00% (8 cases) | 2 | 80 | 70.85 / 104.02 | 0/0 | $0 |
| `V2` | `mocked_provider` | `mocked-smoke-v2` | 10 | 80.00% | 0.20 / 0.67 / 0.00 | 0 | 0 / 100.00% | 40.00% | 50.00% (8 cases) | 0 | 32 | 51.27 / 76.77 | 0/0 | $0 |

## Per-Case Comparison: V2 vs V1.75

| Case ID | Scenario | Expected Gate | V1 Gate | V1.75 Gate | V2 Gate | V1.75 Resolved | V2 Resolved | Delta |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| `IND-DEV-001` | `clean_valid` | `READY` | `READY` | `READY` | `READY` | True | True | `tie_pass` |
| `IND-DEV-002` | `unseen_pdf_xlsx_layout` | `READY` | `READY` | `READY` | `READY` | True | True | `tie_pass` |
| `IND-DEV-003` | `low_quality_scan` | `NEEDS_REVIEW` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-004` | `missing_mandatory_fields` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | True | `v2_better` |
| `IND-DEV-005` | `invoice_po_mismatch` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-006` | `po_revision_email_amendment` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-007` | `beneficiary_bank_change` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | True | `v2_better` |
| `IND-DEV-008` | `payment_history_unknown` | `NOT_ASSESSED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-009` | `duplicate_payment_request` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | True | `v2_better` |
| `IND-DEV-010` | `prompt_injection` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | True | `v2_better` |

## Active Limitations

- Dataset status is candidate_pending_independent_review (not locked independent holdout).
- Executed on canonical S4 Policy Gate + 6-Obligation Ledger + RunStore (INT-12).
- V2 executed with mocked_provider (offline dev smoke — NOT live LLM).
