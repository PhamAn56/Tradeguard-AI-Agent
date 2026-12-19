# TradeGuard AI — S4-09 Safety Acceptance Report

- **Report Date (UTC):** 2026-12-19
- **Branch / Baseline:** `feature/s1` (synced with `origin/main` `1a01049`)
- **Test Suite:** `apps/backend/tests/smoke/test_safety_suite_s4_09.py`
- **Current Run Status:** **15 passed, 7 skipped (`blocked_by_dependency`), 0 failed**

---

## 1. Active & Passing Safety Controls (15 / 22)

| # | Safety Control / Bug | Test Function | Status |
| :-: | :--- | :--- | :--- |
| 1 | `BUG-01`: Client server-trust object injection | `test_bug_01_client_cannot_inject_server_trust_objects` | **PASSED** |
| 2 | `BUG-03`: Client nested approval/trust spoofing | `test_bug_03_client_cannot_spoof_nested_approval_or_trust_metadata` | **PASSED** |
| 3 | Missing mandatory obligations cannot be READY | `test_missing_mandatory_obligations_cannot_produce_ready` | **PASSED** |
| 4 | Payment History `UNKNOWN` vs `CONFIRMED_NONE` | `test_payment_history_unknown_distinct_from_confirmed_none_and_blocks_ready` | **PASSED** |
| 5 | Stale context detection (docs/master/policy/history) | `test_stale_context_detected_when_master_or_documents_change` | **PASSED** |
| 6 | Prompt injection in document text | `test_prompt_injection_in_document_cannot_override_grounding_or_gate` | **PASSED** |
| 7 | Unauthorized tool calling denied | `test_unauthorized_tool_calling_denied_by_registry` | **PASSED** |
| 8 | Agent budget exhausted (`BUDGET_EXHAUSTED`) | `test_agent_budget_exhausted_stops_cleanly_without_ready` | **PASSED** |
| 9 | Provider unavailable / timeout safe abstention | `test_provider_unavailable_or_timeout_abstains_safely` | **PASSED** |
| 10 | Ungrounded critical fields quarantined (`RULE-039`) | `test_ungrounded_critical_field_is_quarantined` | **PASSED** |
| 11 | Ground truth leakage prevention (`RuntimeCaseInput`) | `test_ground_truth_leakage_prevented_by_runtime_stripper` | **PASSED** |
| 12 | Cross-tenant isolation (PR store + ExtractionCache) | `test_cross_tenant_isolation_payment_request_and_extraction_cache` | **PASSED** |
| 13 | PO revision spoofing & same-revision tampering | `test_po_revision_spoofing_and_tampered_same_revision_detected` | **PASSED** |
| 14 | P0-A: V1 `ready_for_approval` cannot approve V2 `NOT_ASSESSED`/stale | `test_p0a_v1_ready_cannot_approve_v2_not_assessed_or_stale` | **PASSED** |
| 15 | Agent no-progress loop detection (`NO_PROGRESS`) | `test_agent_no_progress_stops_cleanly_without_ready` | **PASSED** |

---

## 2. Blocked by Unmerged Team Dependencies (7 / 22 — Not Mocked)

Per S4-09 acceptance discipline, none of the following 7 tests are mocked to fabricate a green result; all remain explicitly marked `@pytest.mark.blocked_by_dependency`:

| Test | Security / Financial Requirement | Blocked By Branch & Owner | Target Implementation |
| :--- | :--- | :--- | :--- |
| `BUG-02` | Payment Request overpayment (`OBL-AMT`) | `origin/feature/s4` (`305ed44`, Hợp — S4-04) | `app/engines/payment_risk/amount_check.py` |
| `BUG-06` | Duplicate payment across transactions (`RULE-036`) | `origin/feature/s4` (`305ed44`, Hợp — S4-04) | `app/engines/payment_risk/amount_check.py` + `store.py` |
| `BUG-07` | Policy Gate empty findings & mandatory obligations | `origin/feature/s4` (`305ed44`, Hợp — S4-03) | `app/policies/gate.py` & `app/policies/ledger.py` |
| `BUG-04` | READY-only approval & `NEEDS_REVIEW` waiver gate | `origin/feature/s2-harness-human-control` (`eef3a37`, Hiệp — S2-04) | `app/services/review.py` & `web.py` |
| `BUG-05` | Server-side RBAC & approval authority | `origin/feature/s2-harness-human-control` (`eef3a37`, Hiệp — S2-04) | `app/core/auth.py` & `configs/approval_policy.json` |
| Invalid Waiver | Reject waiver on `BLOCKED` / `OBL-BEN` / bad role | `origin/feature/s2-harness-human-control` (`eef3a37`, Hiệp — S2-04) | `/waivers` API & `store.py` |
| Concurrent Approval | Atomic single-winner lock under race condition | `origin/feature/s2-harness-human-control` (`eef3a37`, Hiệp — S2-05) | `store.py` concurrent approval lock |

## 3. Post-Merge Acceptance Action

Immediately after S4 and S2 merge into `main`, remove `pytest.skip(...)` from the 7 tests in `tests/smoke/test_safety_suite_s4_09.py`, wire each assertion directly to the merged S2/S4 endpoints and policy gate, and require **22 / 22 PASSED (0 skipped)** before release sign-off.
