# Business & Proposal Metrics Handoff for S5 (Trân)

- **Generated (UTC):** 2026-12-22
- **Repository Commit:** `6e988bd` (`origin/main`, includes PR #15 & PR #16)
- **Strict Discipline:** All figures below strictly separate **Verified Measured Engineering Metrics** (safe to cite as fact in Demo/Proposal) from **Unverified Commercial / Live-LLM Estimates** (must be labelled as estimates until live API key & locked holdout runs complete).

---

## 1. Verified Measured Metrics (Safe for Proposal & Jury Demo)

| Metric | Verified Value | Source / Evidence |
| :--- | :--- | :--- |
| **V1 Deterministic Verification Accuracy (Dev, `N = 68`)** | Precision `100%`, Recall `100%`, FPR `0%`, Critical Misses `0` | `python -m app benchmark --split dev` |
| **V1 Verification Latency** | Median `18.0 ms`, p95 `24.1 ms` | `python -m app benchmark --split dev` |
| **Full End-to-End Docker Stack Latency (Upload PDFs → OCR/Extract → S4 Policy Gate → Evaluate)** | **`0.72 – 0.90 s`** per 5-doc Payment Request (3 consecutive clean Docker + PostgreSQL 16 + Tesseract 5.5.0 passes) | `AN-06` Docker Compose 3-pass acceptance (`smoke_s2.py`) |
| **Tier A Deterministic Parser + Tesseract OCR (`N = 15` dev docs)** | Classification `100%`, Field Accuracy `82.86%` (`100%` standard PDF/XLSX + scanned PNG, `0%` unseen layouts), Latency p50 `12.93 ms` / p95 `596.03 ms` | `evaluation/reports/raw/s1_doc_eval_summary.csv` |
| **Tier A Hallucination Grounding Defense** | **`0.00%`** hallucination false acceptance rate (`0/2` fabricated bank/amount fields accepted) | `s1_doc_eval.py` grounding probe |
| **Tier A Warm Cache Efficiency** | **`100%`** cache hit rate, `0.0 ms` p50 latency, `$0` repeat API cost | `s1_doc_eval.py` |
| **Financial Safety & Access Control** | **`0` Unsafe READY**, **`0` Critical Misses**, **`25/25`** Safety Acceptance Suite PASS, **`11/11`** PostgreSQL 16 UTF-8 Concurrency PASS, **`10/10`** Integrated Acceptance Scenarios PASS, **`1,174 passed, 0 failed`** full pytest (incl. Chromium Playwright XSS test) | CI & local acceptance runs on `6e988bd` |
| **Clean-Environment Repeatability (AC-MVP-011)** | **`3/3` (100%)** identical decisions on fresh SQLite AND fresh Docker + PostgreSQL 16 volumes | `s1_doc_eval.py` & `AN-06` Docker Compose |

---

## 2. Unverified / Estimated Metrics (Must Label as Estimates Until Live Key & Holdout)

| Metric | Current Estimate / Status | Required to Verify |
| :--- | :--- | :--- |
| **Hybrid Extraction LLM Cost / 5-doc Payment Request** | `~$0.00127` cold cache / `$0.00` warm cache *(estimated from mocked Haiku tokens: `1,810 in / 400 out`)* | Metered Anthropic API run (`ANTHROPIC_API_KEY`) on locked holdout |
| **Live Agent V2 Investigation Cost / Payment Request** | **Not yet measured** *(pricing formula wired at `$3/1M in`, `$15/1M out` Sonnet; expected `~$0.01–$0.05` on non-READY cases only, `$0` on READY cases)* | Live run: `python -m app.evaluation.s4_ablation_runner --split holdout --live-v2` |
| **Live Agent V2 Latency** | Offline mocked: `55.98 ms` p50 / `79.81 ms` p95 *(excludes real Anthropic API RTT of ~2–8s per turn)* | Live LLM run |
| **Live Exception Resolution Rate (V2 vs V1.75 vs V1)** | Offline dev smoke (`N = 8` non-READY): V1 `50%`, V1.75 `0%` *(blocked by S3 `_refs_ok` bug)*, V2 mocked `37.5%` | Fix S3 `_refs_ok` + live API key + locked 20-case holdout |
| **Live Unseen-Layout (`≥95%`) & Multi-Scan (`≥85%`) OCR** | Mocked unseen layout `100%`; 1 synthetic PNG scan `100%` | Live API key + independent reviewer holdout |

---

## 3. Recommended Framing for Competition Proposal & Demo

- **Lead with verified strengths:** Deterministic zero-LLM-dependency Policy Gate (`<1s` E2E on Docker + PG16), `0` Unsafe READY, `0` Critical Misses, `0%` hallucination acceptance via verbatim grounding, full RBAC + hash-bound human approval + PostgreSQL advisory locks, and real Chromium XSS protection.
- **Disclose limitations transparently:** Live LLM cost/accuracy benchmarks and the 20-case independent holdout are architecturally wired and locked behind governance gates (`blocked_by_credentials` & `blocked_by_independent_review`), demonstrating evaluation discipline rather than inflated mocked claims.
