# Known Limitations, Cross-Scope Bugs & External Blockers (AN-07)

- **Generated (UTC):** 2026-12-22
- **Repository Commit:** `6e988bd` (`origin/main`)

---

## 1. Cross-Scope Technical Bugs (Outside S1 Ownership — Reported with Root Cause & Patch)

| Severity | Owner | Component | Root Cause & Reproduction | Impact | Recommended Patch |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **P0** | **Thành (S3)** | `apps/backend/app/tools/registry/case_tools.py::_refs_ok` (L263–270) | Only allows `ws.known_doc_ids()` and regex `(DOC\|SHP\|PAY\|SYS)-\d{3}`; **rejects canonical `RULE-xxx`** emitted by S4 Policy Gate. Repro: run `python -m app.evaluation.s4_ablation_runner --split dev`. | V1.75 (`rule_scheduler.py`) fails **8/8** investigation cases (`NO_PROGRESS = 8`, `template_fallback_count = 8`), invalidating fair V2 vs V1.75 comparison. | Validate `evidence_refs` against server-read ledger rule IDs (`ws.state["policy_gate"]` / `ws.state["decision"]`) + `ws.known_doc_ids()`, matching S2 Harness `_validate_control_references` in PR #15 (do **not** arbitrarily widen regex). |
| **P1** | **Hiệp (S2)** | `apps/backend/app/harness/dispatch.py` (PR #15) | (1) `dispatch()` retry loop retries `StaleSnapshotError` / `InvalidReferenceError` on `read_retries` because `denied=False` and `budget.forced=None`. (2) Deduplicated `create_task` returns `ToolResult(True, progress_key=None)`, which resets `NoProgressDetector` in `agent_loop.py`. | Minor budget waste on deterministic read errors; duplicate tasks with casing/whitespace variations could delay `NO_PROGRESS` stop. | (1) Stop retrying when `retryable=False` (`stale_snapshot` / `invalid_reference`). (2) Set `progress_key=f"dedup:{dedup_key}"` on deduplicated `create_task`. |

---

## 2. Policy & Ground-Truth Rulings Pending S4 (Hợp)

1. **`RULE-008` / `RULE-010` Severity (`IND-DEV-005`, `IND-DEV-006`)**: `catalog.py` classifies `RULE-008` and `RULE-010` as `Severity.MAJOR` → S4 Policy Gate returns `NEEDS_REVIEW`, whereas candidate dev spec expected `BLOCKED`.
2. **`RULE-008` with `HumanConfirmedFact`**: Currently remains fail-closed (`blocked_by_policy_review`) when Controller confirms a supporting price fact without an approved PO revision.
3. **`UNKNOWN` Payment History (`IND-DEV-008`)**: S4 `amount_check` emits `RULE-025` + `RULE-036` with `Severity.CRITICAL` (`abstain`), producing `BLOCKED` instead of `NOT_ASSESSED`.
4. **`RULE-039` (`IND-DEV-003`)**: `RULE-039` is `RuleKind.SYSTEM` (Tier A grounding rule), not emitted by Tier B verification check tools on structured JSON fixtures.

---

## 3. Environment & Governance Blockers (Non-Code)

1. **`blocked_by_credentials` (Live LLM):** `ANTHROPIC_API_KEY` is not provisioned in this environment. Live Tier A (`unseen_layout ≥95%`, `scan ≥85%`) and Live Tier C (`V2 live_llm` vs fixed `V1.75`, real token/USD cost & network latency) remain unmeasured.
2. **`blocked_by_independent_review` (Holdout S4-07):** `datasets/evaluation/v2_candidate/holdout_candidate.jsonl` (20 cases) remains `candidate_pending_independent_review` and must be enriched & signed off by an independent reviewer before official holdout scoring.
3. **Enterprise Production Hardening (Post-Competition):** `TG_AUTH_MODE=strict` with enterprise IdP/JWT/SSO, column-level encryption for sensitive beneficiary/bank data, and automated ERP/email connectors remain out of MVP scope.
