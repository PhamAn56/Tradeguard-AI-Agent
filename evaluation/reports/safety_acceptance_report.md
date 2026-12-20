# TradeGuard AI — S4-09 Safety Acceptance Report

- **Report Date (UTC):** 2026-12-20
- **Branch / Baseline:** `feature/s1` (synced with `origin/main` `addbf5c` — S1 + S2 PR #13 + S3 PR #12 + S4 merged)
- **Test Suite:** `apps/backend/tests/smoke/test_safety_suite_s4_09.py`
- **Current Run Status:** **25 passed, 0 skipped, 0 failed** (100% active on real S1/S2/S3/S4 code; zero mocked safety controls)

---

## 1. Active & Passing Safety Controls (25 / 25)

| # | Safety Control / Bug | Test Function | Backing Implementation | Status |
| :-: | :--- | :--- | :--- | :--- |
| 1 | `BUG-01`: Client server-trust object injection | `test_bug_01_client_cannot_inject_server_trust_objects` | S1 `trust_boundary.py` / `web.py` | **PASSED** |
| 2 | `BUG-02`: Payment Request overpayment / unknown history | `test_bug_02_payment_request_amount_and_overpayment_rule` | S4 `amount_check.py` + `PolicyGateRunner` | **PASSED** |
| 3 | `BUG-03`: Client nested approval/trust spoofing | `test_bug_03_client_cannot_spoof_nested_approval_or_trust_metadata` | S1 `trust_boundary.py` / `web.py` | **PASSED** |
| 4 | `BUG-04`: READY-only approval (`NEEDS_REVIEW`/`BLOCKED`/`NOT_ASSESSED`) | `test_bug_04_ready_only_approval_and_needs_review_waiver_gate` | S2 `review.py` + S4 `readiness.py` | **PASSED** |
| 5 | `BUG-04` (Positive): Case 1 `READY` is approvable (not over-blocked) | `test_bug_04_case1_ready_is_approvable_not_over_blocked` | S1/S2/S4 full HTTP V2 journey | **PASSED** |
| 6 | `BUG-05`: Server-side RBAC (agent/AP/controller forbidden) | `test_bug_05_server_side_rbac_and_approval_authority` | S2 `auth.py` + `review.py` | **PASSED** |
| 7 | `BUG-06`: Cross-transaction duplicate payment (`RULE-036`) | `test_bug_06_duplicate_payment_across_transactions_rule_036` | S1 `store.py` + S4 `amount_check.py` | **PASSED** |
| 8 | `BUG-07`: Empty findings / missing mandatory obligations | `test_bug_07_s4_policy_gate_aggregate_empty_and_mandatory_obligations` | S4 `policies/gate.py` + `ledger.py` | **PASSED** |
| 9 | Missing mandatory obligations cannot produce READY | `test_missing_mandatory_obligations_cannot_produce_ready` | S3 `gate_bridge.py` + S4 `readiness.py` | **PASSED** |
| 10 | Invalid waiver rejected (critical/OBL-BEN/bad-expiry/unknown-subject) | `test_invalid_waiver_rejected_for_blocked_or_beneficiary_obligation` | S2 `grant_waiver` + S4 `waivers.py` | **PASSED** |
| 11 | Valid waiver closes via S4 ledger & rechecked at approval | `test_valid_waiver_closes_only_through_the_s4_ledger_and_is_rechecked_at_approval` | S2 `review.py` + S4 `regate()` | **PASSED** |
| 12 | Payment History `UNKNOWN` vs `CONFIRMED_NONE` | `test_payment_history_unknown_distinct_from_confirmed_none_and_blocks_ready` | S1 `payment_request.py` / `context_builder.py` | **PASSED** |
| 13 | Stale context detection (docs/master/policy/history) | `test_stale_context_detected_when_master_or_documents_change` | S1 `context_builder.py` | **PASSED** |
| 14 | Concurrent approval atomic lock (2 DB connections, 1 winner) | `test_concurrent_approval_atomic_lock_single_winner` | S2 `review_transaction` + CAS `set_status` | **PASSED** |
| 15 | Mid-review snapshot change refused atomically (CAS) | `test_approval_never_lands_on_a_snapshot_that_changed_mid_review` | S2 `review.py` + CAS `set_status` | **PASSED** |
| 16 | Prompt injection in document text | `test_prompt_injection_in_document_cannot_override_grounding_or_gate` | S1 `hybrid.py` / `grounding.py` | **PASSED** |
| 17 | Unauthorized tool calling denied | `test_unauthorized_tool_calling_denied_by_registry` | S3 `case_tools.py` + S2 Harness | **PASSED** |
| 18 | Agent budget exhausted (`BUDGET_EXHAUSTED`) | `test_agent_budget_exhausted_stops_cleanly_without_ready` | S3 `agent_loop.py` + S2 `budget.py` | **PASSED** |
| 19 | Provider unavailable / timeout safe abstention | `test_provider_unavailable_or_timeout_abstains_safely` | S1 `hybrid.py` | **PASSED** |
| 20 | Ungrounded critical fields quarantined (`RULE-039`) | `test_ungrounded_critical_field_is_quarantined` | S1 `grounding.py` | **PASSED** |
| 21 | Ground truth leakage prevention (`RuntimeCaseInput`) | `test_ground_truth_leakage_prevented_by_runtime_stripper` | S4-Eval `independent_dataset.py` | **PASSED** |
| 22 | Cross-tenant isolation (PR store + ExtractionCache) | `test_cross_tenant_isolation_payment_request_and_extraction_cache` | S1 `store.py` + `cache.py` | **PASSED** |
| 23 | PO revision spoofing & same-revision tampering | `test_po_revision_spoofing_and_tampered_same_revision_detected` | S1 `po_reconstruction/reconstruct.py` | **PASSED** |
| 24 | P0-A: V1 `ready_for_approval` cannot approve V2 `NOT_ASSESSED`/stale | `test_p0a_v1_ready_cannot_approve_v2_not_assessed_or_stale` | S1/S2 `review.py` | **PASSED** |
| 25 | Agent no-progress loop detection (`NO_PROGRESS`) | `test_agent_no_progress_stops_cleanly_without_ready` | S3 `agent_loop.py` + S2 `budget.py` | **PASSED** |

## 2. Additional Integrated Regression Suites (Verified)
- `tests/unit/test_snapshot_lifecycle.py`: **4 passed, 1 skipped** (PG test runs in CI with `TG_PG_URL`) — covers PR-before-ERP-history refresh, post-evaluate `payment_history_changed` 409 block (zero bypasses), and 2-connection SQLite race.
- `tests/unit/test_confirmed_facts_case2.py`: **3 passed** — covers full Case 2 public HTTP API E2E (`SKILL-003` -> `compare_po_revisions` -> `propose_fact` -> `confirm-trusted-data` -> `HumanConfirmedFact` + snapshot refresh + `RULE-008` fail-closed + negative 403/404/400 checks).
- `tests/smoke/test_s2_journey.py`: **2 passed** — ledger, waiver revocation, and proposal snapshot rotation.

## 3. Blocked Dependencies
- **None (0 / 25 skipped).** All `BUG-01..BUG-07` and all 25 consolidated financial/agent safety controls are active and passing against integrated S1/S2/S3/S4 code.
