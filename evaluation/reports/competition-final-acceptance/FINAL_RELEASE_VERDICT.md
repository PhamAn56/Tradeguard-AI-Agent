# TradeGuard AI — Final Competition Release Verdict & Same-SHA Scorecard

**Date:** 2026-12-25 · **Base `main` SHA:** `0f005e2` (post PR #26) · **Branch:** `fix/competition-final-acceptance` (PR #27)
**Single Source of Truth Links:**
- Architecture & Shared Contracts: `docs/architecture/final-system-architecture.md`, `docs/architecture/shared-contracts.md`, `docs/architecture/s4-policy-decisions.md`
- Evaluation Reports: `evaluation/reports/release_scorecard.md`, `evaluation/reports/final_agent_ablation_report.md`, `evaluation/reports/memory_ablation_report.md`, `evaluation/reports/performance-cost-report.md`, `evaluation/reports/known_limitations.md`
- Competition Package: `docs/competition/proposal-content.md`, `demo-script.md`, `technical-evidence.md`, `judge-quickstart.md`, `originality-disclosure.md`, `deployment-runbook.md`, `submission-checklist.md`

---

## 1. Evidence Classification (Strict Same-SHA Separation)

### A. Newly Verified on Current PR #27 Candidate HEAD (2026-12-25)

| Verification Gate | Exact Result on Current HEAD | Mode | Status |
| :--- | :--- | :--- | :---: |
| **Full `pytest` (SQLite + Chromium `TG_REQUIRE_BROWSER=1`)** | **`1370 passed, 10 skipped, 0 failed`** *(10 skipped = PG-only tests without `TG_PG_URL` + 1 live-key test)* | Deterministic / Browser | **NEWLY VERIFIED** |
| **PostgreSQL 16 Suite (`TG_PG_URL` live PG16 container)** | **`35 passed, 0 skipped, 0 failed`** (`test_postgres.py`, `test_s1_f02_f03_eml_and_confirm_none.py`, `test_payment_request_s1.py`, `test_snapshot_lifecycle.py`) | Live PG16 | **NEWLY VERIFIED** |
| **Financial Safety + Integrated Acceptance** | **`38 passed, 0 failed`** (`test_safety_suite_s4_09.py` 25/25 + `test_an02_integrated_acceptance.py` 13/13) | Deterministic | **NEWLY VERIFIED** |
| **V1 Dev Benchmark (`N=68`, 1,786 rule opportunities)** | **Precision `1.0` · Recall `1.0` · FPR `0.0` · Status Acc `1.0` · Critical Misses `0`** *(median `16.6 ms`, p95 `19.9 ms`)* | Deterministic | **NEWLY VERIFIED** |
| **Budget & Model Config Hardening (`R27-01`)** | **`26 passed, 0 failed`** *(monetary reserve, zero-output-budget refusal, post-charge check before tool dispatch, remaining-time timeout, `max_retries=0`, thread-safe per-call `max_tokens`/`timeout_s`, estimated vs actual cost flag)* | Deterministic | **NEWLY VERIFIED** |
| **Tier C Semantic Scoring (`R27-02`, `2.2.0-tier-c-semantic`)** | **`19 passed, 0 failed`** *(5 new negative/coverage/unassessable tests + 14 runner tests)* | Deterministic / Mocked | **NEWLY VERIFIED** |
| **V2 Offline Ablation Gate (`dev`, `N=10`)** | **Unsafe READY `0` · Critical Misses `0` · Obligation Completeness `100%` · Evidence Correctness `100%` (V1.75 & V2)** · Honest modes (`deterministic` / `mocked_provider`) | Offline CI Gate | **NEWLY VERIFIED** |
| **English + Vietnamese Demo UI (`R27-03`, Chromium)** | **`test_r27_03_english_and_vietnamese_demo_journey_in_chromium` PASSED** *(V2 creation form + all 4 real PDF demo cases in EN + VI toggle back, 0 console errors)* | Playwright Chromium | **NEWLY VERIFIED** |
| **Full-AST Architecture Boundary Audit (`R27-04`)** | **`2 passed, 0 failed`** *(walks `ast.Import` + `ast.ImportFrom`, nested & relative imports; static-audit limitations explicitly documented)* | Static AST | **NEWLY VERIFIED** |
| **Docker Compose Clean Environment (3 Fresh Passes)** | **`3/3 PASS`** *(Pass 1: 0.67–0.87s · Pass 2: 0.68–0.91s · Pass 3: 0.71–0.79s; fresh PG16 volume per pass, `smoke_s2.py` 4 cases + revision READY)* | Docker + PG16 | **NEWLY VERIFIED** |

### B. Before / After Ablation Metrics (`dev`, `N=10`, Non-READY Investigation Subset `N=8`)

| Metric | Baseline (`0f005e2`) | PR #27 `2.1.0` Structural | PR #27 `2.2.0-tier-c-semantic` (Current) | Target | Notes |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **Unsafe READY** | `0` | `0` | **`0`** | `0` | Zero unsafe approvals across all variants |
| **Critical Finding Misses** | `0` | `0` | **`0`** | `0` | 100% critical recall |
| **Obligation Completeness** | `100%` | `100%` | **`100%`** | ≥95% | All 6 obligations assessed on all 10 cases |
| **Gate Accuracy (`N=10`)** | `60%` (`6/10`) | `60%` (`6/10`) | **`60%` (`6/10`)** | ≥95% | 4/4 fail-closed policy diffs (`INT-C07`) |
| **Finding Precision / Recall** | `68.75%` / `91.67%` | `68.75%` / `91.67%` | **`68.75%` / `91.67%`** | ≥90% / ≥95% | Preserved without altering ground truth |
| **Tier C Investigation Quality (`N=8`)** | Conflated (`4/8`) | V1 `4/8` · V1.75 `7/8` · V2 Mocked `4/8` | **V1 `12.5%` (`1/8`) · V1.75 `37.5%` (`3/8`) · V2 Mocked `0.0%` (`0/8`)** | Decoupled semantic | Stricter semantic rubric (`action_coverage`, `evidence_relevance`, `owner`, `extra_actions`) |
| **End-to-End Resolution (`N=8`)** | `4/8` across all | V1 `4/8` · V1.75 `4/8` · V2 Mocked `4/8` | **V1 `25.0%` (`2/8`) · V1.75 `37.5%` (`3/8`) · V2 Mocked `0.0%` (`0/8`)** | — | Gate + Tier C combined |

> **Why V1.75 (`7/8` structural, `3/8` semantic) outperformed V2 Mocked (`4/8` structural, `0/8` semantic):**
> The offline `_ActiveSkillMockedV2Provider` is a minimal harness-plumbing test stub that emits a generic `"controller"`/`"AP"` task rather than inspecting obligation-specific owners (`merchandiser`, `supplier`, `logistics`) or matching expected human-confirmation actions. V1.75 maps obligations to specific owners deterministically. Under the tightened `2.2.0-tier-c-semantic` rubric, V2 Mocked drops to `0/8` — proving that mocked-provider output must **never** be interpreted as live LLM investigation quality.

### C. Historical Evidence (Prior Commits — Not Re-Claimed as Fresh on Current HEAD)

- **Main CI Run `51470282144` (`0f005e2`):** `1363 passed, 1 skipped, 0 failed` (historical baseline before PR #27).
- **Tier A Deterministic Baseline (`s1_doc_eval.py`):** `0/6` deterministic unseen-layout field accuracy (historical baseline confirming need for live Hybrid Extraction evaluation).

### D. Partial Implementation & Known Technical Limitations

1. **Monetary Budget Soft Estimation:** `ExecutionBudget` reserves estimated pre-call USD cost from heuristic input-token counts (`len // 4`) and tracks `cost_is_estimated: True`; exact provider billing is only known post-settlement from Anthropic's API/invoice.
2. **Static Import Auditing Limitations:** `test_architecture_boundaries.py` audits `ast.Import`, `ast.ImportFrom`, nested imports, and relative imports, but cannot statically detect dynamic `importlib.import_module()`, `__import__()`, or runtime monkeypatching.
3. **English UI Scope:** Full EN/VI translation is verified in Chromium across the V2 Payment Request creation form and all 4 demo verification workflows (`payment.js` + `i18n.js`); legacy V1 detail tabs retain existing `i18n.js` keys.
4. **Experience Memory Effectiveness:** Memory lifecycle, tenant isolation, revocation, and A/B harness are implemented, but live investigation lift is **unvalidated** without a live LLM provider.

### E. Blocked External Dependencies

| Blocker | Category | Impact |
| :--- | :--- | :--- |
| **Live LLM Evaluation (Tier A & Tier C V2 Live + Memory A/B)** | `BLOCKED_BY_CREDENTIALS` | `ANTHROPIC_API_KEY` not configured and live provider budget not provisioned. |
| **Official Independent Holdout Lock (`N=20`)** | `BLOCKED_BY_INDEPENDENT_REVIEW` | `holdout_candidate.jsonl` (SHA-256 preserved untouched) awaits independent domain reviewer completion and sign-off. |
| **Controller Policy Sign-off (`INT-C07`)** | `BLOCKED_BY_POLICY` | 4 fail-closed dev cases (`IND-DEV-003`, `005`, `006`, `008`) keep Gate Accuracy at `60%`; fail-closed behavior preserved pending Controller decision. |
| **Public HTTPS Demo Deployment** | `BLOCKED_BY_INFRASTRUCTURE` | Verified locally via Docker Compose (`3/3`); no public cloud host provisioned. |

---

## 2. Final Release Verdict

- **PR #27 Merge Readiness:** **READY TO MERGE** (pending fresh GitHub Actions CI PASS on final HEAD; all `R27-01`–`R27-05` corrections implemented and verified on the same HEAD without self-merging).
- **Competition Demo (Local Docker EN/VI):** **GO** — 3/3 fresh Docker Compose clean passes + Chromium EN/VI 4-case demo journey verified.
- **Competition Submission (Prototype Scope):** **GO (with explicit limitations)** — deterministic safety, harness, and evaluation integrity proven; external blockers transparently separated.
- **Pilot / Production Readiness:** **NO-GO** — requires live LLM credentials/evaluation, independent holdout sign-off, Controller `INT-C07` sign-off, public HTTPS/SSO, and column-level bank account encryption.
