# TradeGuard AI — Integration Readiness Report (S1 + S2 + S3 + S4)

- **Audit Date (UTC):** 2026-12-20
- **Baseline (`origin/main`):** `addbf5c` (includes S1 PR #5/#6/#7/#8, S4 Policy Gate & Ledger, S3 PR #12 Active-Skill Runtime, S2 PR #13 Harness/Human Control/UI V2)
- **Working Branch:** `feature/s1` (synced with `origin/main` `addbf5c`, zero unresolved conflicts)

---

## 1. Integration Status Matrix

| Subsystem | Owner | Integration Status | Verified Interfaces |
| :--- | :--- | :--- | :--- |
| **S1 Data Foundation & Document Intelligence** | An | **INTEGRATED** | `PaymentRequestService`, `ServerContextBuilder`, `extract_hybrid`, `verify_extracted_document`, `reconstruct_po_timeline`, `HumanConfirmedFact` |
| **S2 Harness, RBAC, Waivers, CAS & UI V2** | Hiệp | **INTEGRATED (PR #13)** | `RunStore.review_transaction()`, CAS `set_status(expected_context_hash=...)`, `waiver_revocations`, `s2_actions.py`, `review.py` |
| **S3 Agent Runtime & Active-Skill Dispatch** | Thành | **INTEGRATED (PR #12)** | `select_skill` active-skill dispatch, `ToolRegistry`, `RuleSchedulerProvider` (V1.75), `AnthropicProvider` (V2) |
| **S4 Policy Gate, 6-Obligation Ledger & Rules** | Hợp | **INTEGRATED** | `evaluate_run()`, `PolicyGateRunner`, `StorePaymentLookups`, `readiness_of()`, `regate()` |

---

## 2. Final Integration & Hardening Closed on `feature/s1`

1. **TASK A — Canonical Verification Snapshot Lifecycle (`S1-03`, `INT-01`, `INT-05`, `D-02`):**
   - Wired `PaymentRequestService.refresh_snapshot()` into `POST /api/payment-requests/{pr_id}/documents` and `POST /api/runs/{run_id}/evaluate`.
   - Removed all three temporary `!= "payment_history_changed"` bypasses in `app/services/review.py` and `app/api/v1/endpoints/web.py`.
   - Verified E2E: PR created before ERP history (`BLOCKED`) -> ERP import flags `payment_history_changed` -> `/evaluate` refreshes snapshot, rotates `context_hash`, re-runs S4 Policy Gate (`READY`) -> post-evaluate history mutation blocks approval with `409 stale_context`.
2. **TASK B — Human-confirmed Supporting Facts & Case 2 Public API E2E (`S1-05`, `S1-06`, `INT-07`):**
   - Wired `app/services/s2_actions.py::confirm_proposal()` to validate and persist S1 `HumanConfirmedFact` (`fact_layer="human_confirmed_supporting"`), trigger `PaymentRequestService.refresh_snapshot()`, revoke stale waivers/approvals, and re-run S4 Policy Gate.
   - Original PO values and approval status are never mutated; forbidden bank/trust fields and unauthorized roles (`ap`, `agent`, cross-tenant) are rejected server-side.
   - `RULE-008` remains fail-closed (`blocked_by_policy_review`) pending explicit S4 policy decision from Hợp.
3. **TASK C — S1/S2 Reconciliation (`PR #13`):**
   - `app/repositories/store.py` merged with zero conflicts (preserving S1 tenant-bound PR upsert, normalized invoice lookup, duplicate snapshot hash, AND S2 `review_transaction`, CAS, `waiver_revocations`).
   - `tests/smoke/test_safety_suite_s4_09.py` reconciled with **25/25 passing, 0 skipped** (retaining all S1 security tests and all PR #13 positive/negative HTTP approval, waiver, stale CAS, and 2-connection concurrency tests).
4. **TASK D — Ablation Runner Active-Skill Alignment (`S4-08`, `INT-12`):**
   - Updated offline smoke mock provider to obey PR #12 active-skill dispatch (`select_skill` before skill tools) without weakening Harness or tool allowlists (`NO_PROGRESS = 0`).
   - Separated `critical_finding_miss` / `critical_finding_recall` from `unsafe_ready` in `ablation_interface.py` and `s4_ablation_runner.py`.

---

## 3. Remaining External Blockers (Non-Code)

- **`blocked_by_policy_review` (Hợp / S4):** Whether a controller-confirmed `HumanConfirmedFact` for `unit_price`/`qty` should satisfy or soften `RULE-008` without a revised approved PO. Currently stays fail-closed.
- **`blocked_by_credentials` (S1-07 / S4-08 Live):** `ANTHROPIC_API_KEY` is not provisioned in this environment; live LLM evaluation commands are ready in `evaluation/reports/live_evaluation_readiness.md`.
- **`blocked_by_independent_review` (S4-07):** `datasets/evaluation/v2_candidate/` (20 holdout candidates) awaits sign-off and locking by an independent reviewer before official holdout scoring.
