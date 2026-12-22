# S1-07 Document Intelligence Evaluation Report

- **Generated:** 2026-12-22T04:30:23+00:00
- **Dataset Split:** `synthetic_dev` (15 documents — **NOT independent holdout S4-07**)
- **Provider Mode:** `mocked_offline_dev` (`mock-haiku-dev`; status: `unavailable:ANTHROPIC_API_KEY_or_sdk_missing`)
- **Local Environment:** Tesseract=`True` · Docker=`True` · Live Anthropic API=`False`

> **Honest Evaluation Notice:** Results below use synthetic dev documents and `mocked_offline_dev`. Do **not** claim BRD production targets (Field ≥95% unseen layouts, Scan ≥85%) until measured with a live provider on the locked independent holdout (`S4-07` / `S4-08`). Cost figures are **estimated** from token counts, not metered billing.

## 1. Mode A (Deterministic) vs Mode B (Hybrid + Grounding)

| Metric | Mode A: Deterministic | Mode B: Hybrid (Cold Cache) | Mode B: Hybrid (Warm Cache) |
| :--- | ---: | ---: | ---: |
| Docs Evaluated | 15 | 15 | 15 |
| Classification Accuracy | 100.00% | 100.00% | 100.00% |
| Field Accuracy | 82.86% (29/35) | 100.00% (35/35) | 100.00% (35/35) |
| Critical Field Accuracy | 80.00% | 100.00% | 100.00% |
| Hallucination False Acceptance Rate | 0.00% | 0.00% | 0.00% |
| Abstention Rate | 0.00% | 2.20% | 2.20% |
| LLM Fallback Rate | 0.00% | 26.67% | 26.67% |
| Cache Hit Rate | 0.00% | 0.00% | 100.00% |
| Latency p50 / p95 (ms) | 12.93 / 596.03 | 23.0 / 898.0 | 0.0 / 0.0 |
| Tokens (in / out) | 0 / 0 | 1810 / 400 | 0 / 0 |
| Est. Cost / Doc (USD) | $0 | $0.000254 | $0.000000 |
| Est. Cost / 5-doc Payment Request (USD) | $0 | $0.001270 | $0.000000 |

## 2. Clean-Environment 3x Consecutive Repeatability (AC-MVP-011)

- **Runs:** 3 consecutive fresh SQLite runs
- **100% Identical:** `True`
- **Decisions:** `{"case1_clean": "ready_for_approval", "case2_mismatch": "blocked", "case3_beneficiary_change": "blocked"}`

## 3. Raw Artifacts for S5 (ROI & Unit Economics)

- Raw JSON: `evaluation/reports/s1_doc_eval_raw.json`
- Summary CSV: `evaluation/reports/s1_doc_eval_summary.csv`
