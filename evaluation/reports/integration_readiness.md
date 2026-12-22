# TradeGuard AI — Integration Readiness Report (S1 + S2 + S3 + S4)

- **Audit Date (UTC):** 2026-12-22
- **Baseline (`origin/main`):** `f9c7797` (includes S1 PR #5–#8/#14, S4 Policy Gate & Ledger, S3 PR #12 Active-Skill Runtime, S2 PR #13 Harness/Human Control/UI V2; S2 PR #15 open)
- **Working Branch:** `feature/s1` (synced with `origin/main` `f9c7797`, zero conflicts)

---

## 1. Integration Status Matrix

| Subsystem | Owner | Integration Status | Verified Interfaces & Evidence |
| :--- | :--- | :--- | :--- |
| **S1 Data Foundation, Extraction, Snapshot & Eval** | An | **INTEGRATED & HARDENED** | `PaymentRequestService`, `ServerContextBuilder`, `extract_hybrid`, `verify_extracted_document`, `HumanConfirmedFact`, `s4_ablation_runner.py` (S1-A), `v2_candidate` dev fixtures (S1-B), PDF E2E Cases 1–4, PG16 UTF-8 11/11 PASS |
| **S2 Harness, RBAC, Waivers, CAS & UI V2** | Hiệp | **INTEGRATED (PR #13; PR #15 OPEN)** | `RunStore.review_transaction()`, CAS `set_status`, `waiver_revocations`, `s2_actions.py`, `review.py`; PR #15 adds S2-A error separation, S2-B Playwright CI gate, S2-C payment UX |
| **S3 Agent Runtime & Active-Skill Dispatch** | Thành | **INTEGRATED (1 P0 CONTRACT BUG)** | `select_skill` dispatch, `ToolRegistry`, `RuleSchedulerProvider` (V1.75), `AnthropicProvider` (V2). **Open P0 bug:** `case_tools.py::_refs_ok` rejects canonical `RULE-xxx` IDs, causing V1.75 `0/8` on S4 Policy Gate |
| **S4 Policy Gate, 6-Obligation Ledger & Rules** | Hợp | **INTEGRATED (3 POLICY REVIEWS)** | `evaluate_run()`, `PolicyGateRunner`, `StorePaymentLookups`, `readiness_of()`, `regate()`. Pending policy rulings on `RULE-008` severity/confirmation, `UNKNOWN` history (`NOT_ASSESSED` vs `BLOCKED`), and `RULE-039` Tier A mapping |

---

## 2. S1 Final Integration & Hardening Closed on `feature/s1`

1. **S1-A.1 — Live Evaluation Runner Hardening (`ablation_interface.py`, `s4_ablation_runner.py`, `test_ablation_runner.py`):**
   - Fixed P0 live crash when `evaluate()` returns `ran=False` without `"variant"` (`READY` and `NO_ELIGIBLE_SKILL`).
   - Fixed live `provider_mode` reporting (`provider=None` in `LIVE_LLM` mode so `service.py::pick_provider` stamps `"live"`, never `"injected"`).
   - Strictly excluded `template_fallback_tasks` from Agent task success metrics and added `@model_validator` guards rejecting non-live metadata on `LIVE_LLM` outputs.
   - Added 6 dedicated unit tests covering READY, no-eligible-skill, live success, provider unavailable, deterministic fallback rejection, and provider timeout (**14/14 PASS**).
2. **S1-A.2 & S1-A.3 — PDF End-to-End (Cases 1–4), Evidence Contract & 5-Trigger Snapshot Lifecycle (`test_s1_e2e_pdf_and_evidence_contract.py`):**
   - Verified PDF upload → extraction → grounding → snapshot → S4 Policy Gate → approval/blocking across Cases 1–4 (clean, PO/invoice mismatch, beneficiary change, missing B/L + revision).
   - Verified valid, fabricated, and cross-tenant evidence references and all 5 snapshot invalidation triggers (document revision, payment history change, competing PR, trusted master data change, `HumanConfirmedFact`).
   - Verified real **PostgreSQL 16 UTF-8** snapshot lifecycle & 2-connection mid-approval barrier concurrency (**11/11 PASS**, 0 skipped).
3. **S1-B — Dataset Quality & Evaluation Integrity (`independent_dataset.py`, `dataset_quality_report.md`):**
   - Completed runtime fixtures for the 6 incomplete dev cases (`IND-DEV-003/004/005/006/008/009`) without altering any ground-truth `expected_*` labels and with **0 bytes changed** in `holdout_candidate.jsonl`.
   - Finding Precision improved `20% → 69%`, Recall `67% → 92%`, Obligation Completeness `40% → 100%`, Unsafe READY `0`, Critical Finding Miss `0`.
4. **S1-C — Three-Tier Evaluation (`s1_document_intelligence_report.md`, `s4_ablation_report.md`, `s1_final_acceptance.md`):**
   - Re-ran Tier A with **Tesseract 5.3.4** (`15` synthetic dev docs including real scanned PNG OCR): Deterministic `82.86%` vs Hybrid (mocked) `100.00%`, Hallucination FAR `0.00%`, 3x clean repeatability `True`.
   - Added Tier B/C per-rule TP/FP/FN breakdown, false-blocking, evidence/owner/action correctness, template fallback counts, and cost/tx reporting.

---

## 3. Remaining Cross-Scope & External Blockers

| Blocker | Type | Owner | Impact |
| :--- | :--- | :--- | :--- |
| `case_tools.py::_refs_ok` rejects canonical `RULE-xxx` | Code bug (S3) | Thành | V1.75 scheduler gets `0/8` (8/8 template fallback) on canonical S4 Policy Gate |
| `test_ui_does_not_execute_injected_markup` selector on `main` | Open PR #15 (S2) | Hiệp | Fails on `main` when Playwright is installed; already fixed in open PR #15 |
| Policy rulings (`RULE-008` MAJOR/confirmation, `IND-DEV-008` `UNKNOWN` history, `RULE-039` Tier A) | Policy review (S4) | Hợp | Accounts for the 4 gate/rule mismatches on dev split (`60%` gate accuracy) |
| `ANTHROPIC_API_KEY` not provisioned | `blocked_by_credentials` | Environment | Blocks live Tier A unseen-layout/scan (`≥95%` / `≥85%`) and live V2 Tier C ablation |
| Holdout independent review & manifest lock | `blocked_by_independent_review` | Trân / Reviewer | 20 holdout candidate cases remain unlocked templates until reviewer sign-off |
