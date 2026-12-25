# TradeGuard AI — Technical Evidence Summary (Competition Submission)

**Team:** NovaCore · **Repository:** `https://github.com/PhamAn56/Tradeguard-AI-Agent` · **Date:** 2026-12-25  
**Base `main` SHA:** `0f005e2` (post PR #26) · **Candidate Branch:** `fix/competition-final-acceptance`

> **Evidence Integrity Rule:** Every metric below is explicitly tagged by provenance (`Measured Deterministic`, `Scripted/Mocked`, `Live LLM = BLOCKED_BY_CREDENTIALS`, `Business Assumption`).

---

## 1. System & Architecture Proof
- **Core Principle:** *Harness verifies. Agent investigates. Human decides.*
- **Architecture Boundaries (CI-enforced AST gate in `.github/workflows/backend-ci.yml`):**
  - `app/schemas/` & `app/core/` are pure leaf packages (`0` imports from higher layers).
  - `app/engines/` & `app/policies/` are **100% LLM-free** (deterministic Six-Obligation Ledger & Policy Gate).
  - `app/domain/` is decoupled from concrete SQLite/PostgreSQL `RunStore` via `app/domain/ports.py`.
  - `app/documents/extraction/hybrid.py` uses canonical `resolve_extraction_model()` (`FINAL-B01`), strictly separated from `TG_AGENT_MODEL`.

## 2. Verified Safety & Concurrency Results (`Measured Deterministic`)
| Suite | Result | Scope Verified |
| :--- | :---: | :--- |
| Full `pytest` (SQLite + PG16 + OCR + Playwright) | **`1368+` passed, `0` failed** | End-to-end backend, engines, policies, harness, runtime, memory, UI |
| Financial Safety Suite (`test_safety_suite_s4_09.py`) | **`25/25` PASS** | All 11 non-negotiable financial safety invariants |
| Integrated Acceptance (`test_an02_integrated_acceptance.py`) | **`13/13` PASS** | Clean, PO mismatch, email amendment, BEC, missing B/L, duplicate PR, stale/cross-tenant |
| Adaptive Agent & Hardening (`test_final03` + `test_rel04`) | **`11/11` PASS** | Dynamic skill switching, input-dependent branching, prompt injection, timeout, budget, `NO_PROGRESS` |
| Model Config & Hard Budget (`test_final_b01_b02`) | **`5/5` PASS** | Empty/whitespace env vars, pre-call token check, `max_tokens` cap, cost & wall-time limits |
| PostgreSQL 16 Concurrency (2 independent connections) | **`17/17` PASS** | Concurrent approval CAS, snapshot races, atomic `confirm-none` never overwriting `RECORDED`, memory revoke |
| Playwright Chromium XSS (`test_safety.py`) | **PASS** | Untrusted HTML/JS in documents/emails never executes in browser |
| Docker Clean Environment (`smoke_s2.py`) | **`3/3` PASS** | PG16 Alpine + Tesseract 5.5 + FastAPI + VI/EN UI (`0.72–0.90 s`/case) |

## 3. Three-Tier Evaluation Results (Decoupled Tier C — `scoring_version: 2.1.0-tier-c-decoupled`)
| Tier / Variant | Execution Mode | Key Measured Metrics |
| :--- | :--- | :--- |
| **V1 Baseline (`N = 68` dev)** | `Measured Deterministic` | Precision `1.0`, Recall `1.0`, FPR `0.0`, `0` crit misses, median `~17 ms`, p95 `~21 ms` |
| **Tier A Doc Intel (`N = 15` dev)** | `Measured Deterministic` / `Mocked` | Deterministic `82.86%` (`0/6` unseen, `100%` std+scan PNG); Hybrid mocked `100%`, `0%` Hallucination FAR; Live `BLOCKED_BY_CREDENTIALS` |
| **Tier B Policy Gate (`N = 10` dev)** | `Measured Deterministic` | **`0` Unsafe READY**, **`0` Critical Misses**, **`100%` Obligation Completeness**, Gate Acc `60%` (`6/10`), Precision `68.75%`, Recall `91.67%` *(4/4 diffs are fail-closed policy rulings pending Controller sign-off `INT-C07`)* |
| **Tier C — V1 Workflow (`8` non-READY)** | `Measured Deterministic` | Decoupled Tier C Quality **`50.00%` (`4/8`)**, E2E `50.00%` (`4/8`), `0` tool calls |
| **Tier C — V1.75 Scheduler (`8` non-READY)** | `Measured Deterministic` | Decoupled Tier C Quality **`87.50%` (`7/8`)**, E2E `50.00%` (`4/8`), `62` tool calls, `0 NO_PROGRESS`, `100%` valid evidence |
| **Tier C — V2 Mocked (`8` non-READY)** | `Scripted/Mocked` | Decoupled Tier C Quality `50.00%` (`4/8`), E2E `50.00%` (`4/8`), `32` tool calls |
| **Tier C — V2 Live & Memory A/B** | `Not Yet Evaluated` | `BLOCKED_BY_CREDENTIALS` (`ANTHROPIC_API_KEY` not provisioned) |
| **Official Holdout (`N = 20`)** | `Not Yet Evaluated` | `BLOCKED_BY_INDEPENDENT_REVIEW` (untouched, SHA-256 `92e3127c...59d2`) |

## 4. Exact Reproduction Commands
```bash
# 1. Full offline test suite + V1 baseline
cd apps/backend
pytest -q
python3 -m app benchmark --split dev

# 2. Isolated V2 dev ablation (does not modify tracked reports unless --publish is passed)
python3 -m app.evaluation.s4_ablation_runner --split dev

# 3. Live LLM evaluation (once ANTHROPIC_API_KEY is provisioned)
pip install -e ".[dev,agent,postgres]"
export ANTHROPIC_API_KEY="sk-ant-..."
python3 -m app.evaluation.s1_doc_eval
python3 -m app.evaluation.s4_ablation_runner --split dev --live-v2
```
