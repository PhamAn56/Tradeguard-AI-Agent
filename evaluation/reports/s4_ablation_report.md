# S4-08 Three-Tier Ablation Report (V1 vs V1.75 vs V2)

- **Generated (UTC):** 2026-12-22
- **Baseline Commit:** `f9c7797` (branch `feature/s1`)
- **Dataset:** `datasets/evaluation/v2_candidate/` (`2.0.0-candidate`, `split = dev`, `status = candidate_pending_independent_review`)
- **Raw Machine-Readable Output:** `evaluation/reports/s4_ablation_dev_smoke.json` (and auto-generated summary `evaluation/reports/s4_ablation_dev_smoke.md`)
- **Live LLM Status:** `blocked_by_credentials` (`ANTHROPIC_API_KEY` not provisioned in environment; V2 below is `mocked_provider` offline dev smoke and is **never** labelled `live_llm`).

---

## 1. S1-A Runner Hardening Summary (Before vs After)

| Issue Identified at `f9c7797` | Root Cause | Fix Implemented & Verified |
| :--- | :--- | :--- |
| **Live V2 crash on `READY` / no-skill cases** | `s4_ablation_runner.py:491` checked `ev_res.get("variant") != "v2"` unconditionally, even when `service.py:130-139` returned `ran=False` without `"variant"`. | Guarded live provider verification with `if ran:`; recorded explicit `stop_reason` (`SKIPPED_READY` / `NO_ELIGIBLE_SKILL`) and `skip_reason`. |
| **Live V2 misstamped as `provider_mode="injected"`** | `V2AgentAdapter` instantiated `AnthropicProvider()` and passed `provider=provider`, hitting `service.py:73` (`"injected"`) instead of `"live"`. | Passed `provider=None` in `LIVE_LLM` mode so `pick_provider()` stamps `provider_mode="live"`, and enforced strict `@model_validator` in `ablation_interface.py`. |
| **Template fallback counted as Agent success** | `V175RuleSchedulerAdapter` & `V2AgentAdapter` fell back to `ev_res.get("template_fallback_tasks")` when computing `has_actionable_tasks`. | Strictly count only `ev_res.get("tasks")`; track `template_fallback_used` and `template_fallback_count` separately. |

All 6 required runner scenarios (`READY`, no eligible skill, live V2 success, provider unavailable, deterministic fallback rejection, provider timeout) are covered in `apps/backend/tests/unit/test_ablation_runner.py` (**14/14 PASS**).

---

## 2. Three-Tier Evaluation Summary (Dev Split, `N = 10` Cases)

### Tier A — Document Intelligence (`s1_doc_eval.py`, `N = 15` synthetic dev docs with Tesseract 5.3.4)
- **Mode A (Deterministic Parser + Tesseract OCR):** Classification `100.00%`, Field Accuracy `82.86%` (`29/35`), Critical Field `80.00%`, Hallucination FAR `0.00%`, Latency p50/p95 `12.93 / 596.03 ms`, Cost `$0`.
- **Mode B (Hybrid + Grounding, Cold Cache, `mocked_offline_dev`):** Classification `100.00%`, Field Accuracy `100.00%` (`35/35`), Critical Field `100.00%`, Hallucination FAR `0.00%`, Abstention `2.20%`, Latency p50/p95 `23.0 / 898.0 ms`, Est. Cost `$0.000254/doc` (`$0.001270` per 5-doc PR).
- **Mode B (Warm Cache):** Cache Hit `100.00%`, Latency p50/p95 `0.0 / 0.0 ms`, Cost `$0`.
- *Note:* Live unseen-layout (`≥95%`) and live scan (`≥85%`) targets remain unverified until `ANTHROPIC_API_KEY` is provisioned on the locked holdout.

### Tier B — Verification (Canonical S4 Policy Gate, Identical Across V1 / V1.75 / V2)
- **Gate Accuracy:** `60.00%` (6/10 — see `dataset_quality_report.md` for the 4 S4/GT contract discrepancies on `IND-DEV-003, 005, 006, 008`)
- **Finding Precision / Recall / Clean-Case FPR:** `0.69 / 0.92 / 0.00` (`11 TP, 5 FP, 1 FN`)
- **Critical Finding Misses / Recall:** `0 / 100.00%`
- **Unsafe READY:** `0` | **False Blocking:** `0`
- **Obligation Completeness:** `100.00%` (10/10)

### Tier C — Investigation Comparison (Non-READY Cases Only, `N = 8` Investigation Cases)

| Variant | Execution Mode | Inv-Only Resolved (8 cases) | Evidence Valid | Task Owner Correct | Action Correct | Template Fallback | NO_PROGRESS | Tool Calls | Latency p50 / p95 (ms) | Tokens (in/out) | Cost Total / Avg (USD) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :--- | :--- |
| `V1` | `deterministic` | `50.00%` (4/8) | `100%` | `50%` | `100%` | `0` | `0` | `0` | `35.15 / 55.11` | `0 / 0` | `$0 / $0` |
| `V1.75` | `deterministic` | `0.00%` (0/8) | `0%` | `0%` | `0%` | **`8`** | `2` | `56` | `60.59 / 71.24` | `0 / 0` | `$0 / $0` |
| `V2` | `mocked_provider` | `50.00%` (4/8) | `75%` | `50%` | `100%` | `0` | `0` | `32` | `49.52 / 70.65` | `0 / 0` | `$0 / $0` |

---

## 3. Root Cause of V1.75 `0/8` Failure (Cross-Scope Bug for S3 / Thành)

- **File:** `apps/backend/app/tools/registry/case_tools.py` line 265 (`_refs_ok`) vs `apps/backend/app/agents/providers/rule_scheduler.py` lines 46, 60, 70.
- **Root Cause:** Canonical S4 Policy Gate emits `RULE-xxx` IDs (`RULE-008`, `RULE-021`, `RULE-036`, etc.). `RuleSchedulerProvider` (V1.75) passes those `f["rule_id"]` values as `evidence_refs` into `create_task`, `draft_request`, and `finish`. However, `case_tools.py::_refs_ok` only permits `ws.known_doc_ids()` or regex `(DOC|SHP|PAY|SYS)-\d{3}` — it **rejects every canonical `RULE-xxx` ID** with `ToolDenied`. As a result, V1.75 fails all 8 investigation cases and falls back to V1 templates (`template_fallback_count = 8`).
- **Recommended Patch for S3 (Thành):** Do **not** blindly widen the regex. Instead, validate `evidence_refs` against the current run's server-read ledger rule IDs (`ws.state["policy_gate"]` / `ws.state["decision"]`) plus `ws.known_doc_ids()`, consistent with S2 Harness's `_validate_control_references` in PR #15.
- **Impact on Comparison:** Until Thành patches `case_tools.py::_refs_ok` and a live `ANTHROPIC_API_KEY` is provided, the V2 vs V1.75 delta (`4/8` vs `0/8`) is confounded by the S3 reference bug and mocked V2 provider, and must **not** be claimed as proof of live V2 superiority.
