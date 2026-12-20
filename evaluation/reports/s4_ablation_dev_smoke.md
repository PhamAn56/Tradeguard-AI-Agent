# S4-08 Ablation Benchmark Report (Dev Smoke (Partial / Pre-Integration))

- **Generated (UTC):** 2026-12-20T07:19:54+00:00
- **Git Commit SHA:** `637af64`
- **Dataset:** `v2_candidate` (`2.0.0-candidate`, status: `candidate_pending_independent_review`, split: `dev`)
- **Rule Mapping Version:** `1.0.0`
- **Verification Engine:** `s4_policy_gate_integrated` *(canonical S4 Policy Gate + 6-Obligation Ledger + RunStore)*
- **Scoring Discipline:** Strict scoring — `Inv Resolved` requires exact Gate match, zero unsafe READY, non-abnormal stop, ALL expected risk findings matched (`exp <= pred`), and structured role/action/evidence alignment.

## Summary Metrics

| Variant | Execution Mode | Model | Cases | Gate Acc | Finding P / R / FPR | Unsafe READY / Crit | Obl Complete | Inv Resolved | Tool Calls | Latency p50/p95 (ms) | Tokens (in/out) | Est Cost (USD) |
| :--- | :--- | :--- | ---: | ---: | :--- | ---: | ---: | ---: | ---: | :--- | :--- | ---: |
| `V1` | `deterministic` | `deterministic-v1` | 10 | 80.00% | 0.11 / 0.46 / 0.00 | 0 / 0 | 20.00% | 40.00% | 0 | 36.79 / 68.95 | 0/0 | $0 |
| `V1.75` | `deterministic` | `rule-scheduler-v1.75` | 10 | 80.00% | 0.11 / 0.46 / 0.00 | 0 / 0 | 20.00% | 20.00% | 88 | 80.66 / 127.01 | 0/0 | $0 |
| `V2` | `mocked_provider` | `mocked-smoke-v2` | 10 | 80.00% | 0.11 / 0.46 / 0.00 | 0 / 0 | 20.00% | 20.00% | 24 | 54.64 / 61.68 | 0/0 | $0 |

## Per-Case Comparison: V2 vs V1.75

| Case ID | Scenario | Expected Gate | V1 Gate | V1.75 Gate | V2 Gate | V1.75 Resolved | V2 Resolved | Delta |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| `IND-DEV-001` | `clean_valid` | `READY` | `READY` | `READY` | `READY` | True | True | `tie_pass` |
| `IND-DEV-002` | `unseen_pdf_xlsx_layout` | `READY` | `READY` | `READY` | `READY` | True | True | `tie_pass` |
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
- Executed on canonical S4 Policy Gate + 6-Obligation Ledger + RunStore (INT-12).
- V2 executed with mocked_provider (offline dev smoke — NOT live LLM).
