# Final Document Intelligence Evaluation Report (AN-04 / Tier A)

- **Generated (UTC):** 2026-12-22
- **Repository Commit:** `6e988bd` (`origin/main`)
- **Dataset Split:** `synthetic_dev` (`N = 15` documents: 5 PDF + 5 XLSX + 2 unseen-layout PDF + 1 hallucination probe PDF + 1 blank/unreadable PDF + 1 scanned PNG image) — **NOT locked independent holdout**
- **Local Environment:** Tesseract `5.3.4` (host) / `5.5.0` (Docker) · Docker `OK` · `ANTHROPIC_API_KEY = Not Provisioned`
- **Live LLM Status:** **`BLOCKED_BY_ENVIRONMENT` (`blocked_by_credentials`)** — Mode B below uses `mocked_offline_dev` (`mock-haiku-dev`) and is **never** claimed as proof of live production targets.
- **Raw Artifacts:** `evaluation/reports/raw/s1_doc_eval_raw.json`, `evaluation/reports/raw/s1_doc_eval_summary.csv`

---

## 1. Mode A (Deterministic Parser + Tesseract OCR) vs Mode B (Hybrid + Grounding)

| Metric | Mode A: Deterministic + Tesseract | Mode B: Hybrid Cold Cache (`mocked_offline_dev`) | Mode B: Hybrid Warm Cache (`mocked_offline_dev`) | Internal Target (Live Holdout) | Status |
| :--- | ---: | ---: | ---: | :---: | :--- |
| Docs Evaluated | `15` | `15` | `15` | — | `synthetic_dev` |
| Classification Accuracy | `100.00%` | `100.00%` | `100.00%` | — | Verified offline |
| Overall Field Accuracy | `82.86%` (`29/35`) | `100.00%` (`35/35`) | `100.00%` (`35/35`) | — | Verified offline |
| Critical Field Accuracy | `80.00%` | `100.00%` | `100.00%` | — | Verified offline |
| Unseen-Layout Field Accuracy | `0.00%` (`0/6`) | `100.00%` (`6/6`, mocked) | `100.00%` (`6/6`, cached) | `≥95%` (live) | **BLOCKED (`blocked_by_credentials`)** |
| Scanned PNG OCR Accuracy (Tesseract) | `100.00%` (`2/2` on `scan_inv.png`) | `100.00%` (`2/2`) | `100.00%` (`2/2`) | `≥85%` (live multi-scan) | **PARTIAL** (1 synthetic scan; needs live scan holdout) |
| Grounding / Hallucination False Acceptance | `0.00%` | **`0.00%`** (`0/2` fabricated fields accepted) | **`0.00%`** | `0%` | **PASS** (verified by probe) |
| Abstention Rate | `0.00%` | `2.20%` | `2.20%` | Fail-closed | **PASS** |
| Cache Hit Rate | `0.00%` | `0.00%` | **`100.00%`** | — | **PASS** |
| Latency p50 / p95 (ms) | `12.93 / 596.03` | `23.00 / 898.00` | `0.00 / 0.00` | — | Offline (excludes real LLM network RTT) |
| Tokens (in / out) | `0 / 0` | `1,810 / 400` *(mocked)* | `0 / 0` | — | Estimated |
| Est. Cost / Doc (USD) | `$0.000000` | `$0.000254` *(est.)* | `$0.000000` | — | Estimated |
| Est. Cost / 5-doc Payment Request (USD) | `$0.000000` | `$0.001270` *(est.)* | `$0.000000` | — | Estimated |

---

## 2. Clean-Environment 3x Consecutive Repeatability (AC-MVP-011)

- **Fresh SQLite Runs:** `3/3` consecutive runs **100% identical** (`case1_clean: ready_for_approval`, `case2_mismatch: blocked`, `case3_beneficiary_change: blocked`).
- **Docker Compose + PostgreSQL 16 + Tesseract 5.5.0:** Verified separately in `final_system_acceptance.md` (3/3 identical passes on Cases 1–4 + revision).

---

## 3. Command to Execute Live Document Intelligence Evaluation (When Key Provisioned)

```bash
cd apps/backend
export ANTHROPIC_API_KEY="sk-ant-..."
python -m app.evaluation.s1_doc_eval
```
