# TradeGuard AI — Live Evaluation Readiness (S1-07 & S4-08)

- **Audit Date (UTC):** 2026-12-20
- **Environment Check (Local Windows Dev Machine):**
  - `ANTHROPIC_API_KEY`: **NOT SET** (`False`)
  - `anthropic_provider.available()`: **`False`**
  - Local `tesseract`: **NOT INSTALLED** (enforced in GitHub Actions CI Ubuntu runner)
  - Local PostgreSQL (`TG_PG_URL`): **NOT SET** (enforced in GitHub Actions CI with PostgreSQL 16)
  - Local Docker: **NOT INSTALLED**
- **Live S1-07 Status:** **`blocked_by_credentials`** (no mocked provider metrics are reported as live LLM)
- **Live S4-08 Status:** **`blocked_by_credentials` + `blocked_by_independent_review`** (`v2_candidate` unlocked; S1/S2/S3/S4 code integration is COMPLETE)

---

## 1. Existing Reproducible Baselines (Already Generated & Validated)

- **S1-07 Deterministic / Offline Baseline:** `evaluation/reports/s1_document_intelligence_report.md` (raw JSON/CSV in `s1_doc_eval_raw.json`, `s1_doc_eval_summary.csv`).
- **S4-08 Offline Dev Smoke (V1 vs V1.75 vs Mocked V2 on Integrated S4 Policy Gate):** `evaluation/reports/s4_ablation_dev_smoke.md` & `evaluation/reports/s4_ablation_dev_smoke.json`.
  - Runner parity verified across all 3 adapters (`V1FixedWorkflowAdapter`, `V175RuleSchedulerAdapter`, `V2AgentAdapter`): all receive identical `RuntimeCaseInput` (zero `expected_*` ground truth leakage), obey PR #12 active-skill dispatch (`NO_PROGRESS = 0`), separate `critical_finding_miss` from `unsafe_ready`, keep clean `READY` cases at 0 LLM calls, and refuse to label `V1.75` or `mocked_provider` as `live_llm`.
- **V1 Synthetic Dev Benchmark:** `N = 68`, Precision `1.0`, Recall `1.0`, FPR `0.0`, Status Accuracy `1.0`, Critical Misses `0`.

---

## 2. Exact Commands to Execute Once Credentials & Independent Review Are Ready

### Step A — Configure Environment Variables
```powershell
$env:ANTHROPIC_API_KEY = "<your-anthropic-api-key>"
$env:TG_EXTRACTION_MODEL = "claude-haiku-4-5-20251001"   # optional override
$env:TG_AGENT_MODEL = "claude-sonnet-4-20250514"         # optional override
```
Ensure the `agent` extra is installed:
```powershell
cd apps/backend
pip install -e ".[dev,agent]"
```

### Step B — Run S1-07 Live Document Intelligence Evaluation (Deterministic vs Hybrid LLM/VLM + Grounding)
```powershell
cd apps/backend
python -m app.evaluation.s1_doc_eval --live
```
Outputs updated live metered metrics (field accuracy, critical field accuracy, grounding precision, hallucination false acceptance, abstention rate, fallback rate, cache hit rate, latency p50/p95, input/output tokens, USD cost/document) to `evaluation/reports/s1_document_intelligence_report.md` for S5 (Trân) ROI & Unit Economics.

### Step C — Run S4-08 Live Ablation Benchmark (Only After Independent Holdout Lock)
```powershell
cd apps/backend
python -m app.evaluation.s4_ablation_runner --split holdout --live-v2
```
Collects Finding Precision/Recall/FPR, Gate Accuracy, Unsafe READY, Critical Finding Miss / Recall, Investigation Resolution Rate (non-READY cases only), Tool Calls, `NO_PROGRESS`, Latency p50/p95, Token Usage, Cost per Payment Request, and per-case **V2 vs V1.75** deltas on the locked independent holdout.
