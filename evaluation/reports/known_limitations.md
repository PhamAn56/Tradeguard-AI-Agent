# Known Limitations & Remaining Blockers (Post Cross-Role Integration)

- **Generated (UTC):** 2026-12-22
- **Integrated Branch:** `fix/final-system-integration`

---

## 1. Previously Open Cross-Role Bugs — Now RESOLVED on `fix/final-system-integration`

| Bug | Resolution |
| :--- | :--- |
| S3 `case_tools.py::_refs_ok` rejecting canonical `RULE-xxx` | **RESOLVED (INT-C01):** Both S2 `dispatch.py` and S3 `case_tools.py` now delegate to S4 `app/policies/rule_refs.py::resolve_citation` (Single Source of Truth). V1.75 recovered from `0/8` → `4/8` (`0` `NO_PROGRESS`, `0` template fallback). |
| S2 `dispatch.py` retry on `stale_snapshot`/`invalid_reference` & dedup `progress_key=None` | **RESOLVED (INT-C04):** Added `_is_non_retryable_harness_error()` and `progress_key=f"dedup:{dedup_key}"` in `app/harness/dispatch.py`. |
| Fabricated `"SYS-001"` / `"ind-dev-001-inv"` fallbacks | **RESOLVED (INT-C02):** Removed from both `rule_scheduler.py` and `s4_ablation_runner.py`. |

---

## 2. Remaining Policy Decisions (`BLOCKED_BY_POLICY` — Controller / Business Owner)

Confirmed in S4 handoff (`docs/architecture/s4-policy-gate-handoff.md`):
1. **`RULE-008` / `RULE-010` Severity (`IND-DEV-005`, `006`)**: `catalog.py` defines them as `Severity.MAJOR` → `NEEDS_REVIEW`, while dev spec expected `BLOCKED`.
2. **`RULE-008` + `HumanConfirmedFact`**: Remains fail-closed (`Closure.FIX` only) pending Controller decision on whether email confirmation closes or softens `RULE-008`.
3. **`IND-DEV-003` (`RULE-039` / unreadable total) & `IND-DEV-008` (`UNKNOWN` payment history)**: Policy Gate keeps both `BLOCKED` (Critical ABSTAIN per BRD §7–8), not lowered to `NEEDS_REVIEW`/`NOT_ASSESSED`.
4. **`RULE-012`–`017` when due basis requires no PL/B/L**: Mandatory in catalog; stays fail-closed (`NOT_ASSESSED`) per BRD until Controller specifies `applies_when`.

---

## 3. Remaining Environment & Governance Blockers (Non-Code)

1. **`BLOCKED_BY_CREDENTIALS` (Live LLM):** `ANTHROPIC_API_KEY` not provisioned. Live Tier A (`unseen_layout ≥95%`, `scan ≥85%`) and Live Tier C (`V2 live_llm` vs fixed `V1.75`, real token/USD cost & network latency) are unmeasured.
2. **`BLOCKED_BY_INDEPENDENT_REVIEW` (Holdout S4-07):** `datasets/evaluation/v2_candidate/holdout_candidate.jsonl` (20 cases) remains `candidate_pending_independent_review` until independent reviewer enrichment & sign-off.
3. **Controlled Experience Memory (`app/memory/experience.py`):** **Implemented with full safety invariants** (human-only provenance, tenant+supplier scope, bank/secret redaction, hint-only never evidence, rollback via `revoke()`), **but effectiveness not validated** (`memory enabled vs disabled` live A/B awaits `ANTHROPIC_API_KEY` and locked holdout).
4. **Enterprise Pilot Hardening (Post-Competition):** `TG_AUTH_MODE=strict` with enterprise IdP/JWT/SSO, column-level encryption for sensitive bank data, and live ERP/email connectors.
