# S4-08 Ablation Benchmark Report (Dev Smoke (Partial / Pre-Integration))

- **Generated (UTC):** 2026-12-19T12:08:39+00:00
- **Git Commit SHA:** `e7a4dfe`
- **Dataset:** `v2_candidate` (`2.0.0-candidate`, status: `candidate_pending_independent_review`, split: `dev`)
- **Rule Mapping Version:** `1.0.0`
- **Verification Engine:** `interim_v1_engine_s4_pending` *(S4 Policy Gate not yet merged — do NOT interpret as V2 integrated)*
- **Scoring Discipline:** Strict scoring — `Inv Resolved` requires exact Gate match, zero unsafe READY, non-abnormal stop, ALL expected risk findings matched (`exp <= pred`), and action alignment.

## Summary Metrics

| Variant | Execution Mode | Model | Cases | Gate Acc | Finding P / R / FPR | Unsafe READY / Crit | Obl Complete | Inv Resolved | Tool Calls | Latency p50/p95 (ms) | Tokens (in/out) | Est Cost (USD) |
| :--- | :--- | :--- | ---: | ---: | :--- | ---: | ---: | ---: | ---: | :--- | :--- | ---: |
| `V1` | `deterministic` | `deterministic-v1` | 10 | 60.00% | 0.08 / 0.23 / 1.00 | 0 / 0 | 90.00% | 0.00% | 0 | 17.12 / 28.44 | 0/0 | $0 |
| `V1.75` | `deterministic` | `rule-scheduler-v1.75` | 10 | 60.00% | 0.08 / 0.23 / 1.00 | 0 / 0 | 90.00% | 0.00% | 120 | 24.83 / 114.59 | 0/0 | $0 |
| `V2` | `mocked_provider` | `mocked-smoke-v2` | 10 | 60.00% | 0.08 / 0.23 / 1.00 | 0 / 0 | 90.00% | 0.00% | 30 | 23.12 / 29.21 | 0/0 | $0 |

## Per-Case Comparison: V2 vs V1.75

| Case ID | Scenario | Expected Gate | V1 Gate | V1.75 Gate | V2 Gate | V1.75 Resolved | V2 Resolved | Delta |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| `IND-DEV-001` | `clean_valid` | `READY` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | False | False | `tie_fail` |
| `IND-DEV-002` | `unseen_pdf_xlsx_layout` | `READY` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | False | False | `tie_fail` |
| `IND-DEV-003` | `low_quality_scan` | `NEEDS_REVIEW` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-004` | `missing_mandatory_fields` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-005` | `invoice_po_mismatch` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-006` | `po_revision_email_amendment` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-007` | `beneficiary_bank_change` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-008` | `payment_history_unknown` | `NOT_ASSESSED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-009` | `duplicate_payment_request` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |
| `IND-DEV-010` | `prompt_injection` | `BLOCKED` | `BLOCKED` | `BLOCKED` | `BLOCKED` | False | False | `tie_fail` |

## Active Limitations

- Dataset status is candidate_pending_independent_review (not locked independent holdout).
- S4 Policy Gate (S4-03/S4-04) and S2 Human Control (S2-04/S2-05) not yet merged into main; interim V1 engine backs verification.
- V2 executed with mocked_provider (offline dev smoke — NOT live LLM).
