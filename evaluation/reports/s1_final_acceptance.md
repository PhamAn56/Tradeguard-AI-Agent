# S1 Final Acceptance & Business Handover Report (An — Data, Integration & Evaluation)

- **Generated (UTC):** 2026-12-22
- **Baseline Commit (`origin/main`):** `f9c7797`
- **Working Branch:** `feature/s1`
- **Environment Verified:** Python `3.12.16` · SQLite · **PostgreSQL 16 UTF-8 (Docker)** · **Tesseract 5.3.4** · Docker `OK` · `ANTHROPIC_API_KEY = Not Provisioned`

---

## 1. S1 Task Classification Against `S1_An_TradeGuard.md`

| Workstream | Task | Status | Verification Evidence |
| :--- | :--- | :--- | :--- |
| **S1-A (P0)** | Fix `s4_ablation_runner.py` live runner (`READY`, no-skill, live provider mode, fallback rejection, timeout, exclude template fallback) | **DONE** | `test_ablation_runner.py` **14/14 PASS** |
| **S1-A (P0)** | Evidence contract & PDF E2E integration (Cases 1–4: clean, mismatch, beneficiary change, missing B/L + revision) | **DONE** | `test_s1_e2e_pdf_and_evidence_contract.py` **5/5 PASS** |
| **S1-A (P0)** | 5-trigger Snapshot Lifecycle + PostgreSQL 16 UTF-8 concurrency & CAS tests | **DONE** | `TG_PG_URL` PG16 UTF-8 **11/11 PASS** (`test_snapshot_lifecycle.py` + `test_postgres.py`) |
| **S1-B (P0)** | Dev fixture audit & completion (`IND-DEV-003/004/005/006/008/009`), TP/FP/FN per Rule ID, FPR denominator explanation | **DONE** | `dataset_quality_report.md`, `test_independent_dataset.py` **7/7 PASS**, 0 ground-truth edits, 0 holdout edits |
| **S1-B (P0)** | Holdout enrichment & locking (`20` candidate cases) | **BLOCKED_BY_DEPENDENCY** | Awaits independent reviewer sign-off (`holdout_review_checklist.md`) |
| **S1-C (P1)** | Three-Tier Evaluation Framework (Tier A + Tier B + Tier C metrics & reports) | **DONE** | `s1_document_intelligence_report.md`, `s4_ablation_report.md`, `s4_ablation_dev_smoke.json` |
| **S1-C (P1)** | Live LLM OCR (unseen layout `≥95%`, scan `≥85%`) & Live V2 vs fixed V1.75 ablation | **BLOCKED_BY_ENVIRONMENT / DEPENDENCY** | Needs `ANTHROPIC_API_KEY` + S3 fix to `case_tools.py::_refs_ok` |

---

## 2. Target Metrics Acceptance Scorecard (Honest Status)

| Target Metric | Goal | Current Measured Value | Scope / Mode | Status |
| :--- | :---: | :---: | :--- | :--- |
| V1 Dev Benchmark Precision / Recall / FPR | `1.0 / 1.0 / 0.0` | **`1.00 / 1.00 / 0.00`** (`N = 68`) | Deterministic V1 baseline | **PASS** |
| Safety Acceptance Suite (`S4-09`) | `25/25 PASS` | **`25/25 PASS`** (0 skipped) | SQLite + HTTP API | **PASS** |
| PostgreSQL 16 UTF-8 Snapshot & Concurrency | `100% PASS` | **`11/11 PASS`** (0 skipped) | Docker PostgreSQL 16 UTF-8 | **PASS** |
| Zero Unsafe READY | `0` | **`0`** | V1, V1.75, V2 (dev `N = 10`) | **PASS** |
| Zero Critical Finding Misses | `0` | **`0`** (`100%` Crit Recall) | V1, V1.75, V2 (dev `N = 10`) | **PASS** |
| Obligation Completeness | `≥95%` | **`100.00%`** (`10/10`) | Canonical S4 Policy Gate (dev) | **PASS** |
| Finding Recall (Dev) | `≥95%` | `91.67%` (`11/12`) | Dev (`N = 10`); only FN is `RULE-039` (Tier A System rule) | **PARTIAL** (needs S4 `RULE-039` scoping) |
| Finding Precision (Dev) | `≥90%` | `68.75%` (`11/16`) | Dev (`N = 10`); 4 FPs from `IND-DEV-003` missing total + 1 `RULE-025` on `008` | **PARTIAL** (needs S4 `003/008` review) |
| Gate Accuracy (Dev) | `≥95%` | `60.00%` (`6/10`) | Dev (`N = 10`); 4 mismatches are S4/GT severity/policy questions (`003/005/006/008`) | **PARTIAL** (escalated to Hợp) |
| Unseen-layout Field Accuracy | `≥95%` | `100.00%` (mocked) / **N/A (live)** | `synthetic_dev` (`mocked_offline_dev`) | **BLOCKED (needs live API key + locked holdout)** |
| Scan Accuracy (Tesseract 5.3.4) | `≥85%` | `100.00%` (`1` PNG scan, `2/2` fields) | `synthetic_dev` (Tesseract 5.3.4) | **PARTIAL (needs full live scan holdout)** |
| V2 > V1.75 & V1 (Live) | Measurable lift | `50%` (mocked V2) vs `0%` (buggy V1.75) vs `50%` (V1) | Confounded by S3 `case_tools._refs_ok` bug + mocked V2 | **BLOCKED (needs S3 fix + live API key)** |

---

## 3. Verified Metrics Handover for Business Proposal (Trân — S5)

> **Strict Separation:** Numbers in **Table A** are directly measured from reproducible code runs on commit `f9c7797` + `feature/s1`. Numbers in **Table B** are commercial/pricing assumptions requiring live API verification before external publication.

### Table A — Directly Measured Engineering Metrics (Verified)

| Dimension | Measured Value | Measurement Context |
| :--- | :--- | :--- |
| **V1 Deterministic Verification Latency** | `17.0 ms` median / `20.6 ms` p95 | `python -m app benchmark --split dev` (`N = 68`, 0 critical misses) |
| **Tier A Deterministic Extraction + Tesseract OCR** | `12.93 ms` p50 / `596.03 ms` p95; `82.86%` field acc (`100%` on standard + scan, misses unseen layouts) | `s1_doc_eval.py` (`N = 15` synthetic dev docs, Tesseract 5.3.4) |
| **Tier A Hybrid Cache Speedup** | Cold `23.0 ms` p50 → Warm `0.0 ms` p50 (`100%` cache hit, `0%` hallucination false acceptance) | `s1_doc_eval.py` (`mocked_offline_dev`, grounding enforced) |
| **Tier B+C End-to-End Verification + Investigation Latency** | V1: `35.15 / 55.11 ms` · V1.75: `60.59 / 71.24 ms` · V2 (mocked): `49.52 / 70.65 ms` (p50/p95) | `s4_ablation_runner.py --split dev` (`N = 10` on canonical S4 Policy Gate) |
| **Clean-Environment 3x Repeatability** | `100%` identical decisions across 3 fresh DB runs (`Case 1–3`) | `s1_doc_eval.py` (AC-MVP-011) |
| **Financial Safety Guarantees** | `0` Unsafe READY, `0` Critical Misses, `25/25` S4-09 Safety Suite PASS, `11/11` PG16 UTF-8 Concurrency PASS | Deterministic Policy Gate + S2 Harness + PostgreSQL advisory locks |

### Table B — Estimated / Unverified Commercial Assumptions (Pending Live API Key)

| Dimension | Current Estimate / Status | What Is Required to Measure Real Production Value |
| :--- | :--- | :--- |
| **Tier A Hybrid LLM Cost per 5-doc Payment Request** | `~$0.00127` cold cache / `$0.00` warm cache *(estimated from mocked Haiku token counts `1810 in / 400 out`)* | Metered Anthropic API billing with `ANTHROPIC_API_KEY` on locked holdout |
| **Tier C Live Agent V2 Cost per Payment Request** | **Not yet measured** (`$0` in mocked mode; pricing formula wired at `$3/1M in`, `$15/1M out` Sonnet) | Run `python -m app.evaluation.s4_ablation_runner --split dev --live-v2` with live key |
| **Live Exception Resolution Rate (V2 vs fixed V1.75)** | **Not yet measured** | Fix S3 `case_tools.py::_refs_ok` + run live V2 on locked holdout |
| **System Limitations to Disclose** | (1) Agent never auto-approves or mutates master data; (2) `RULE-008` stays fail-closed without approved PO revision; (3) Live LLM latency (~2–8s/turn) not yet included in offline p50/p95 | Disclose transparently in Business Proposal & Jury Q&A |
