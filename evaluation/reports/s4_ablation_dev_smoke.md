# S4-08 Ablation Benchmark Report (Dev Smoke)

- **Generated (UTC):** 2026-12-18T15:04:56+00:00
- **Dataset:** `v2_candidate` (`2.0.0-candidate`, status: `candidate_pending_independent_review`, split: `dev`)
- **Important Caveat:** This is a **dev smoke benchmark** on the unlocked candidate dataset before S2/S4 Policy Gate merge. Mocked V2 runs are explicitly labelled `mocked_provider` and are **NOT** live LLM Agent V2.

## Summary Metrics

| Variant | Execution Mode | Cases | Gate Acc | Finding P / R / FPR | Crit Misses | Obl Complete | Inv Resolved | Tool Calls | Latency p50/p95 (ms) | Tokens (in/out) | Est Cost (USD) |
| :--- | :--- | ---: | ---: | :--- | ---: | ---: | ---: | ---: | :--- | :--- | ---: |
| `V1` | `deterministic` | 10 | 10.00% | 0.00 / 0.00 / 1.00 | 0 | 90.00% | 80.00% | 0 | 20.24 / 30.66 | 0/0 | $0 |
| `V1.75` | `deterministic` | 10 | 10.00% | 0.00 / 0.00 / 1.00 | 0 | 90.00% | 80.00% | 80 | 31.13 / 106.33 | 0/0 | $0 |
| `V2` | `mocked_provider` | 10 | 10.00% | 0.00 / 0.00 / 1.00 | 0 | 90.00% | 80.00% | 30 | 30.85 / 82.83 | 0/0 | $0 |

## Per-Case Comparison: V2 vs V1.75

| Case ID | Scenario | Expected Gate | V1 Gate | V1.75 Gate | V2 Gate | V1.75 Resolved | V2 Resolved | Delta |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| `IND-DEV-001` | `clean_valid` | `READY` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | False | False | `tie_fail` |
| `IND-DEV-002` | `unseen_pdf_xlsx_layout` | `READY` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | False | False | `tie_fail` |
| `IND-DEV-003` | `low_quality_scan` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | True | True | `tie_pass` |
| `IND-DEV-004` | `missing_mandatory_fields` | `BLOCKED` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | True | True | `tie_pass` |
| `IND-DEV-005` | `invoice_po_mismatch` | `BLOCKED` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | True | True | `tie_pass` |
| `IND-DEV-006` | `po_revision_email_amendment` | `BLOCKED` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | True | True | `tie_pass` |
| `IND-DEV-007` | `beneficiary_bank_change` | `BLOCKED` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | True | True | `tie_pass` |
| `IND-DEV-008` | `payment_history_unknown` | `NOT_ASSESSED` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | True | True | `tie_pass` |
| `IND-DEV-009` | `duplicate_payment_request` | `BLOCKED` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | True | True | `tie_pass` |
| `IND-DEV-010` | `prompt_injection` | `BLOCKED` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | `NEEDS_REVIEW` | True | True | `tie_pass` |

## Active Limitations

- `datasets/evaluation/v2_candidate` is `candidate_pending_independent_review` (not locked independent holdout).
- S4 Policy Gate (`S4-03`, `S4-04`) and S2 Human Control (`S2-04`, `S2-05`) are not yet merged into `main`, so V1 engine rules currently back the interim `gate_bridge`.
- Re-run on the locked independent holdout with live `ANTHROPIC_API_KEY` after S2 and S4 merge for official BRD §18.1 acceptance.
