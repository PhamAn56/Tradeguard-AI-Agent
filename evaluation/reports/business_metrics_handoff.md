# Business & Proposal Metrics Handoff for S5 (Trân)

- **Generated (UTC):** 2026-12-22
- **Integrated Branch:** `fix/final-system-integration` (unifies S1 + S2 + S3 + S4)
- **Discipline:** Strictly separates **Allowed Verified Claims** (directly measured on integrated code) from **Unverified / Blocked Claims** (must NOT be stated as proven fact until live LLM & locked holdout runs complete).

---

## 1. Allowed Claims for Proposal & Demo (Directly Measured & Verified)

| Claim / Metric | Verified Value | Evidence |
| :--- | :--- | :--- |
| **V1 Deterministic Verification Accuracy (Dev, `N = 68`)** | Precision `100%`, Recall `100%`, FPR `0%`, Critical Misses `0` | `python -m app benchmark --split dev` |
| **V1 Deterministic Latency** | Median `18.3 ms`, p95 `22.2 ms` | `python -m app benchmark --split dev` |
| **Full Docker Stack E2E Latency (PDF Upload → OCR → Policy Gate → Evaluate)** | **`0.72 – 0.90 s`** per 5-doc Payment Request (`3/3` identical clean Docker + PG16 + Tesseract 5.5.0 passes) | `AN-06` Docker Compose acceptance (`smoke_s2.py`) |
| **Tier A Deterministic Parser + Tesseract OCR (`N = 15` dev docs)** | Classification `100%`, Field Accuracy `82.86%` (`100%` standard + PNG scan, `0%` unseen layouts), p50 `12.93 ms` / p95 `596.03 ms` | `evaluation/reports/raw/s1_doc_eval_summary.csv` |
| **Hallucination Grounding Defense** | **`0.00%`** hallucination false acceptance rate (`0/2` fabricated bank/amount fields accepted) | `s1_doc_eval.py` grounding probe |
| **Warm Extraction Cache** | **`100%`** cache hit rate, `0.0 ms` p50 latency, `$0` repeat API cost | `s1_doc_eval.py` |
| **Integrated Investigation Baseline (Dev, `N = 8` non-READY)** | After INT-F01 unification: V1 `4/8`, fixed V1.75 **`4/8`** (`0` `NO_PROGRESS`, `0` template fallback, `100%` valid evidence, `88%` task owner accuracy), mocked V2 **`4/8`** (`0` `NO_PROGRESS`, `0` template fallback, `100%` valid evidence) | `evaluation/reports/raw/s4_ablation_dev_smoke.json` |
| **Financial Safety & Concurrency** | **`0` Unsafe READY**, **`0` Critical Misses**, **`25/25`** Safety Suite PASS, **`11/11`** PostgreSQL 16 UTF-8 Concurrency PASS, **`13/13`** Integrated E2E Scenarios PASS, Chromium Playwright XSS PASS | Integrated CI & local runs |

---

## 2. Unverified Claims (Must Label as Estimates / Pending — Do NOT Claim as Proven)

| Claim / Metric | Current Status | Blocker |
| :--- | :--- | :--- |
| **Live Unseen-Layout (`≥95%`) & Multi-Scan (`≥85%`) OCR Accuracy** | Not yet measured live (mocked unseen `100%`, 1 synthetic PNG scan `100%`) | `BLOCKED_BY_CREDENTIALS` & `BLOCKED_BY_INDEPENDENT_REVIEW` |
| **Live Agent V2 Superiority (+15 pp over fixed V1.75)** | Not yet measured live (mocked V2 ties fixed V1.75 at `4/8` on dev) | `BLOCKED_BY_CREDENTIALS` & `BLOCKED_BY_INDEPENDENT_REVIEW` |
| **Real Metered API Cost per Payment Request** | Estimated only: `~$0.00127` cold cache extraction (`mocked` Haiku tokens); live Agent V2 cost not yet metered | `BLOCKED_BY_CREDENTIALS` |
| **Continuous Learning / Experience Memory Effectiveness** | **Implemented with safety guards**, but live effectiveness (memory enabled vs disabled) **not yet validated** | `BLOCKED_BY_CREDENTIALS` |
| **Enterprise Production Readiness** | Competition MVP / Demo-ready; enterprise pilot still requires strict IdP/SSO auth, column encryption, and live ERP connectors | Post-competition scope |
