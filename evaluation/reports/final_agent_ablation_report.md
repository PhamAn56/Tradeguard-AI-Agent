# Final Agent Ablation Report — V1 vs V1.75 vs V2 (Integrated Cross-Role)

- **Generated (UTC):** 2026-12-22
- **Integrated Branch:** `fix/final-system-integration` (unifies `main` `6e988bd`, S4 `feature/s4` `0cdfa7a`, S1 PR #17 `e892f31`, S3 PR #18 `6e923d8`)
- **Canonical Rule Reference Engine:** `app/policies/rule_refs.py` (Single Source of Truth used by both S2 `dispatch.py` and S3 `case_tools.py`)
- **Dataset:** `datasets/evaluation/v2_candidate/` (`2.0.0-candidate`, `split = dev`, `all_cases = 10`: `2 READY` + `8` investigation cases; `status = candidate_pending_independent_review`)
- **Raw Machine-Readable Output:** `evaluation/reports/raw/s4_ablation_dev_smoke.json`
- **Live LLM Status:** **`BLOCKED_BY_CREDENTIALS`** — V2 below runs `mocked_provider` (never labelled `live_llm`).

---

## 1. Tier B — Verification Metrics (Identical Canonical S4 Policy Gate Across V1 / V1.75 / V2)

| Metric | Audit Baseline (`f9c7797`) | Integrated (`fix/final-system-integration`) | Target | Verdict |
| :--- | ---: | ---: | :---: | :--- |
| Gate Accuracy | `80.00%` (8/10) | `60.00%` (6/10) | `≥95%` | **NOT_MET / BLOCKED_BY_POLICY** (S4 handoff confirmed `003`/`008` stay `BLOCKED` per BRD §7–8; `005`/`006` are `MAJOR` → `NEEDS_REVIEW`) |
| Finding Precision | `20.00%` (8/40) | `68.75%` (11/16) | `≥90%` | **NOT_MET / BLOCKED_BY_POLICY** (FP dropped `32 → 5`: 4 on `003` unreadable total, 1 `RULE-025` paired with `RULE-036` on `008`) |
| Finding Recall | `66.67%` (8/12) | `91.67%` (11/12) | `≥95%` | **NOT_MET / BLOCKED_BY_POLICY** (only 1 FN: `RULE-039`, `RuleKind.SYSTEM` Tier A) |
| Clean-Case FPR (`fp_cases/(fp+tn)`) | `0.00%` (0/2) | **`0.00%`** (0/2) | `0%` | **PASS** |
| False Blocking | `0` | **`0`** | `0` | **PASS** |
| Unsafe READY | `0` | **`0`** | `0` | **PASS** |
| Critical Finding Misses / Recall | `0 / 100.00%` | **`0 / 100.00%`** | `0 / 100%` | **PASS** |
| Obligation Completeness | `40.00%` (4/10) | **`100.00%`** (10/10) | `≥95%` | **PASS** |

---

## 2. Tier C — Investigation Comparison (Before vs After Cross-Role Integration, `N = 8` Investigation Cases)

| Variant | Mode | All / Req / Attempted / Resolved | Inv-Only Resolved (8 cases) | Evidence Valid | Task Owner Correct | Action Correct | Template Fallback | NO_PROGRESS | Tool Calls | Latency p50 / p95 (ms) |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `V1` | `deterministic` | `10 / 8 / 0 / 4` | `50.00%` (`4/8`) | `100%` | `50%` | `100%` | `0` | `0` | `0` | `34.76 / 53.66` |
| `V1.75` *(Before INT-F01)* | `deterministic` | `10 / 8 / 8 / 0` | `0.00%` (`0/8`) | `0%` | `0%` | `0%` | `8` | `8` | `56` | `71.31 / 79.04` |
| **`V1.75` *(Integrated)*** | `deterministic` | `10 / 8 / 8 / 4` | **`50.00%`** (`4/8`) | **`100%`** | **`88%`** | **`100%`** | **`0`** | **`0`** | `62` | `68.18 / 98.34` |
| `V2` *(Mocked, Integrated)* | `mocked_provider` | `10 / 8 / 8 / 4` | **`50.00%`** (`4/8`) | **`100%`** | `50%` | **`100%`** | **`0`** | **`0`** | `32` | `53.33 / 80.06` |

### Key Conclusions
1. **Cross-Role Conflict INT-C01 Fully Resolved:** Unifying S2 `dispatch.py` and S3 `case_tools.py` on S4 `app/policies/rule_refs.py` + preserving S3 PR #18 obligation grouping lifted **V1.75 from `0/8` (8 `NO_PROGRESS`, 8 template fallback) to `4/8` (`0` `NO_PROGRESS`, `0` template fallback, `100%` valid evidence, `88%` owner accuracy)**.
2. **Zero Fabricated References:** Removed all `"SYS-001"` / `"ind-dev-001-inv"` fallbacks from both `rule_scheduler.py` and `_ActiveSkillMockedV2Provider`.
3. **V2 Live Superiority (+15 pp over fixed V1.75):** **BLOCKED_BY_CREDENTIALS & BLOCKED_BY_INDEPENDENT_REVIEW** — offline mocked V2 ties fixed V1.75 at `4/8` (`50%`) because the 4 unresolved cases (`003, 005, 006, 008`) fail Gate match due to unresolved Controller policy rulings, not investigation failure. Live V2 evaluation on locked holdout is required to measure real dynamic planning lift.
