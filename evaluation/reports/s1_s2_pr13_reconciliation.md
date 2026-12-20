# S1 (`feature/s1`) vs S2 Draft PR #13 (`feature/s2-harness-human-control`) Reconciliation Matrix

- **Audit Date (UTC):** 2026-12-20
- **Baseline (`origin/main`):** `3d43aed` (includes PR #8 S1, PR #9/#11 S4, PR #10 S2, PR #12 S3)
- **Compared Branches:**
  - `feature/s1` (An): D-02/D-03/D-04, TASK A Canonical Snapshot Lifecycle, TASK B `HumanConfirmedFact`, INT-12 S4-integrated ablation runner, INT-13 22/22 S4-09 safety suite
  - Draft PR #13 (`origin/feature/s2-harness-human-control` @ `810d759`, Hiệp): `waiver_revocations`, `review_transaction`, CAS `set_status(expected_context_hash=...)`, `s2_actions.py`, UI V2 `payment.js`, S4-09 safety suite updates

---

## 1. File-by-File & Semantic Conflict Matrix

| File | Conflict Type | S1 (`feature/s1`) Changes | PR #13 (`810d759`, Hiệp) Changes | Reconciliation Strategy |
| :--- | :--- | :--- | :--- | :--- |
| `apps/backend/app/repositories/store.py` | **Disjoint hunks (0 line overlap)** | `save_payment_request` tenant-bound upsert (D-03) + `get_payment_history_record` normalized lookup & collision fail-closed (D-04) | `waiver_revocations` table, `review_transaction()`, CAS `set_status(expected_context_hash=...)`, `list_waivers()` join | Clean auto-merge; keep BOTH S1 security fixes AND S2 review transaction / CAS guard. Frozen 5 S1/S4 signatures unchanged. |
| `apps/backend/tests/smoke/test_safety_suite_s4_09.py` | **Git content conflict** | Activated the 4 remaining skipped tests (`BUG-04`, `BUG-05`, `invalid_waiver`, `concurrent_approval`) -> 22/22 active | Also activated the 4 skipped tests + added positive approval, valid waiver, stale snapshot & concurrent approval tests | **Merge PR #13 first** (or union both suites), preserving ALL positive approval / valid waiver / stale / concurrent tests from PR #13 alongside S1's security tests. Never drop any test. |
| `apps/backend/app/services/s2_actions.py` <-> `app/domain/confirmed_facts.py` | **Semantic integration point** | `HumanConfirmedFact` contract (layer separation, forbidden bank/trust fields, allowed roles, snapshot/revision/subject binding) + `refresh_snapshot()` | `confirm_proposal()` records `confirmed_proposals`, revokes waivers, rotates `context_hash`, calls `reverify()` | Wire `confirm_proposal()` to validate commercial facts through `HumanConfirmedFact` and call `PaymentRequestService.refresh_snapshot()` when a PR is linked (coordinate An + Hiệp). |
| `apps/backend/app/domain/context_builder.py` <-> PR #13 `review.py` | **Semantic integration point** | `VerificationSnapshot` (`v2.1`, `verification_snapshot_id`, `confirmed_facts_hash`, `duplicate_context_hash`) + `refresh_snapshot()` | PR #13 feedback: PR created before ERP history needs controlled refresh instead of permanent stale | Call `PaymentRequestService.refresh_snapshot()` on upload/re-evaluate before `evaluate_run()`; never ignore `payment_history_changed` to allow approval. |
| `apps/backend/tests/smoke/test_safety.py` | **Pre-existing UI V2 selector drift (Owner: Hiệp)** | Untouched by S1 | UI V2 replaced V1 `table.tx` with `dashboard.js` | Hiệp updates Playwright selector in `test_ui_does_not_execute_injected_markup` to match NovaCore UI V2. |

---

## 2. Recommended Merge Order

1. **Merge S1 PR (`feature/s1`) OR PR #13 (`feature/s2-harness-human-control`)** — whichever merges second rebases onto `main` and unions `test_safety_suite_s4_09.py` (preserving 100% of both positive and negative S4-09 tests).
2. **Coordinate S1 + S2 + S4 follow-up:** Connect `s2_actions.confirm_proposal` -> `HumanConfirmedFact` & `PaymentRequestService.refresh_snapshot()`, and confirm with Hợp whether S4 policy allows human-confirmed commercial facts to close `RULE-008` without re-uploading a revised PO (`blocked_by_policy_review`).
