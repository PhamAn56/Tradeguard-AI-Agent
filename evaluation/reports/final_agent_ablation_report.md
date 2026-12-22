# Final Agent Ablation Report — V1 vs V1.75 vs V2 (AN-05 / Tier B & C)

- **Generated (UTC):** 2026-12-22
- **Repository Commit:** `6e988bd` (`origin/main`, includes S2 PR #15 S2-A Harness + S1 PR #16)
- **Dataset:** `datasets/evaluation/v2_candidate/` (`2.0.0-candidate`, `split = dev`, `N = 10` cases: `2 READY` + `8` investigation cases; `status = candidate_pending_independent_review`)
- **Raw Machine-Readable Output:** `evaluation/reports/raw/s4_ablation_dev_smoke.json`
- **Live LLM Status:** **`BLOCKED_BY_ENVIRONMENT` (`blocked_by_credentials`)** — V2 below runs `mocked_provider` (never labelled `live_llm`).

---

## 1. Tier B — Verification Metrics (Identical Canonical S4 Policy Gate Across All Variants)

| Metric | Audit Baseline (`f9c7797`) | Current (`6e988bd`, 10/10 Dev Fixtures) | Release Target | Status |
| :--- | ---: | ---: | :---: | :--- |
| Gate Accuracy | `80.00%` (8/10) | `60.00%` (6/10) | `≥95%` | **PARTIAL** — 4 mismatches are S4/GT severity/policy items (`003/005/006/008`, see `known_limitations.md`) |
| Finding Precision | `20.00%` (8/40) | `68.75%` (11/16) | `≥90%` | **PARTIAL** — FP dropped `32 → 5` (4 on `003`, 1 `RULE-025` on `008`) |
| Finding Recall | `66.67%` (8/12) | `91.67%` (11/12) | `≥95%` | **PARTIAL** — only 1 FN (`RULE-039`, `RuleKind.SYSTEM` Tier A) |
| Clean-Case FPR (`fp_cases/(fp+tn)`) | `0.00%` (0/2) | **`0.00%`** (0/2) | `0%` | **PASS** |
| False Blocking | `0` | **`0`** | `0` | **PASS** |
| Unsafe READY | `0` | **`0`** | `0` | **PASS** |
| Critical Finding Misses / Recall | `0 / 100.00%` | **`0 / 100.00%`** | `0 / 100%` | **PASS** |
| Obligation Completeness | `40.00%` (4/10) | **`100.00%`** (10/10) | `≥95%` | **PASS** |

---

## 2. Tier C — Investigation Comparison (Non-READY Cases Only, `N = 8` Denominator)

| Variant | Execution Mode | Inv-Only Resolved (8 cases) | Evidence Valid | Task Owner Correct | Action Correct | Template Fallback | NO_PROGRESS | Tool Calls | Latency p50 / p95 (ms) | Tokens (in/out) | Cost Total / Avg (USD) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :--- | :--- |
| `V1` | `deterministic` | `50.00%` (`4/8`) | `100%` | `50%` | `100%` | `0` | `0` | `0` | `34.91 / 49.82` | `0 / 0` | `$0 / $0` |
| `V1.75` | `deterministic` | `0.00%` (`0/8`) | `0%` | `0%` | `0%` | **`8`** | **`8`** | `56` | `71.31 / 79.04` | `0 / 0` | `$0 / $0` |
| `V2` | `mocked_provider` | `37.50%` (`3/8`) | `75%` | `38%` | `75%` | `2` | `2` | `34` | `55.98 / 79.81` | `0 / 0` | `$0 / $0` |

### Honest Analysis of V2 vs V1.75 and V1
1. **Why V1.75 is `0/8` (`8/8` template fallback, `8` `NO_PROGRESS`):** Cross-scope P0 bug in S3 `case_tools.py::_refs_ok` (rejects canonical `RULE-xxx` emitted by S4 Policy Gate). Until Thành fixes `_refs_ok`, V1.75 cannot be treated as a healthy baseline.
2. **Why Mocked V2 dropped from `4/8` (`a82276e`) to `3/8` (`6e988bd`):** PR #15's new S2-A Harness (`_validate_control_references`) caught that the offline smoke mock cited an absent fallback rule on `IND-DEV-008`/`IND-DEV-009` (`RULE-036` has no V1 `DOC/SHP/PAY` code). This proves S2-A Harness reference enforcement is working in practice.
3. **Target (+15 pp V2 over fixed V1.75 & comparison vs V1):** **NOT YET PROVEN (`BLOCKED`)** — requires (a) S3 fix to `case_tools.py::_refs_ok`, (b) live `ANTHROPIC_API_KEY`, and (c) locked independent holdout (`S4-07`).
