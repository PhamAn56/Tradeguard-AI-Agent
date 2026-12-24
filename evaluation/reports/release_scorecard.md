# TradeGuard AI — Release Acceptance Scorecard & Release Candidate Checklist

**Date:** 2026-12-24
**Branch:** `fix/s1-pr24-main-integration` (branched from `origin/main` `81dc8bb`, cleanly integrating PR #24 `166a2e0` + `S1-F02` + `S1-F03` + `REL-A4` + `REL-A5` + `REL-A6`)
**Policy Catalog Version:** `v2-draft-2026-12-18` · **Dev Dataset Version:** `v2_candidate` (`dev_candidate.jsonl`, `N = 10`) · **Holdout Status:** `candidate_pending_independent_review` (`N = 20`, untouched)

---

## 1. Release Acceptance Scorecard (Section 17)

| Criterion | Priority | Target | Measured Result | Mode / Evidence | Verdict |
| :--- | :--- | :--- | :--- | :--- | :---: |
| **Full CI (`backend-ci`)** | Mandatory | PASS | PASS (`main` `81dc8bb` run `51470282144`: `1334 passed, 1 skipped, 0 failed`; fresh PR CI pending push) | GitHub Actions (SQLite + PG16 + Playwright XSS + V1 benchmark) | **MET** |
| **PR #24 on `main` (`S1-F01`)** | Mandatory | Patch verified on `main` | Integrated cleanly onto `origin/main` (`166a2e0` -> `eml.py`, `confirm-none`, role bypass closed, `temperature` fix) + hardened (`S1-F02`/`S1-F03`) | `test_v2_review_integrity.py` + `test_s1_f02_f03_eml_and_confirm_none.py` | **MET (in PR)** |
| **Financial Safety** | Mandatory | `0` unsafe READY | **`0`** unsafe READY (`25/25` safety suite, `13/13` integrated acceptance, atomic PG `confirm-none`) | Deterministic + Harness + PG16 | **MET** |
| **Critical Findings** | Mandatory | `0` critical misses | **`0`** critical misses (`100%` critical recall on V1 `N=68` & V2 dev `N=10`) | Deterministic | **MET** |
| **Obligation Completeness** | Target | ≥95% | **`100.00%`** (`10/10`) | Deterministic | **MET** |
| **Gate Accuracy** | Target | ≥95% | **`60.00%`** (`6/10`) | Deterministic — 4/4 diffs are fail-closed policy rulings (`INT-C07`) | **NOT_MET** (`BLOCKED_BY_POLICY`) |
| **Finding Precision** | Target | ≥90% | **`68.75%`** (`11/16`) | Deterministic — pending Controller sign-off (`INT-C07`) | **NOT_MET** (`BLOCKED_BY_POLICY`) |
| **Finding Recall** | Target | ≥95% | **`91.67%`** (`11/12`) | Deterministic — 1 diff is `RULE-039` system rule (`IND-DEV-003`) | **NOT_MET** (`BLOCKED_BY_POLICY`) |
| **Live Document Intelligence** | Target | ≥95% unseen / ≥85% scan | Det `82.86%` (`0/6` unseen, `100%` std+scan PNG); Hybrid mocked `100%`; Live **N/A** | Deterministic + Mocked; Live `BLOCKED_BY_CREDENTIALS` | **BLOCKED_BY_CREDENTIALS** |
| **Agent Autonomy** | Target | Adaptive tool use verified | **11/11** adaptive & hardening scenarios PASS (`test_final03` + `test_rel04`) | Scripted `PolicyProvider` on real Harness/Engine; Live N/A | **PARTIAL** *(contract MET, live blocked)* |
| **Agent Value (V2 vs V1.75)** | Target | V2 > V1.75 measurable | V1 `4/8` (`50%`), V1.75 `4/8` (`50%`, `0 NO_PROGRESS`), V2 mocked `4/8` (`50%`), Live V2 **N/A** | Deterministic / Mocked; Live `BLOCKED_BY_CREDENTIALS` | **BLOCKED_BY_CREDENTIALS** |
| **Memory Effectiveness** | Optional | A/B evaluation | Safety invariants + Controller revoke API `100%` PASS; Scripted A/B `-2` tool calls; Live A/B **N/A** | `test_final04_memory_ab.py` + `test_memory_api.py` | **PARTIAL** *(live blocked)* |
| **Independent Holdout** | Eval req | Reviewer approved | `20` holdout candidates audited (note: need full multi-doc fixtures before lock), **not self-locked** | `holdout_evaluation_report.md` | **BLOCKED_BY_INDEPENDENT_REVIEW** |
| **Docker Stability** | Mandatory release | `3/3` clean passes | **`3/3`** identical clean passes (PG16 Alpine + Tesseract 5.5.0 + App + UI) | `infrastructure/docker/smoke_s2.py` | **MET** |
| **E2E Demo (4 Cases)** | Mandatory release | 4 cases working | **4/4** cases verified (`Clean`, `PO mismatch`, `Beneficiary change`, `Missing B/L -> revision READY`) | API + Docker + Playwright XSS | **MET** |
| **Commercial Evidence** | Business | Separate measured vs assumed | Strictly separated into 4 tiers in `business_metrics_handoff.md` & `commercial-validation-kit.md` | No fabricated interviews/WTP/pilots | **MET** |

---

## 2. Release Candidate Checklist (`FINAL-10` / `REL-A5`)

- **Base Main SHA:** `81dc8bb` (merges PR #15–#23; PR #24 cleanly integrated on `fix/s1-pr24-main-integration`)
- **Dataset Versions:**
  - V1 Dev Benchmark: `datasets/evaluation/v1/` (`N = 68`, `precision = 1.0`, `recall = 1.0`, `FPR = 0.0`)
  - V2 Dev Candidate: `datasets/evaluation/v2_candidate/dev_candidate.jsonl` (`N = 10`, `8` non-READY)
  - V2 Holdout Candidate: `datasets/evaluation/v2_candidate/holdout_candidate.jsonl` (`N = 20`, SHA-256 `92e3127c15dd45e8ac5bf4e50ca36ba546395cf5bda555ce5501e0af7c0559d2`, status `candidate_pending_independent_review`)
- **Policy Version:** `v2-draft-2026-12-18` (`apps/backend/app/policies/catalog.py`)
- **Model Configuration:**
  - Default runtime without `ANTHROPIC_API_KEY`: deterministic fallback to `V1.75` (`RuleSchedulerProvider`, `provider_mode="deterministic_fallback"`), explicitly surfaced in API & UI.
  - Live LLM configuration: `ANTHROPIC_API_KEY`, optional `TG_EXTRACTION_MODEL`, `TG_AGENT_MODEL`.
- **Deployment Configuration:**
  - `infrastructure/docker/docker-compose.yml` (PostgreSQL 16 Alpine + `/api/health` healthchecks + Tesseract 5.5.0 + Uvicorn FastAPI + static VI/EN frontend).
  - Auth boundary: `TG_AUTH_MODE=demo` (local demo role selector) vs `TG_AUTH_MODE=strict` (constant-time token verification via `TG_AUTH_TOKENS_JSON`).
  - **Public URL Status:** Not deployed to a paid public server; runs reproducibly via local Docker Compose (`http://localhost:8000`).
- **Known Limitations:** See [`known_limitations.md`](known_limitations.md).
