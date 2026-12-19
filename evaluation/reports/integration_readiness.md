# TradeGuard AI — Integration Readiness Report (S1 + S2 + S3 + S4)

- **Audit Date (UTC):** 2026-12-18
- **Baseline (`origin/main`):** `9959253` (includes PR #5 S1-01..S1-03, PR #3 S3 Agent Runtime, PR #6 S1-04..S1-07 + S4-07..S4-09)
- **Audited Unmerged Branches (Dry-run via temporary detached worktree, zero commits/pushes):**
  - **S2 (`origin/feature/s2-harness-human-control` — Hiệp):** `eef3a37`
  - **S4 (`origin/feature/s4` — Hợp):** `305ed44`

---

## 1. Dry-Run Merge Conflict Matrix

### A. `origin/main` (`9959253`) + S2 (`eef3a37`, Hiệp) — **5 hard conflicts + 1 semantic overlap**

| File | Conflict Type | Root Cause | Resolution Plan | Responsible Owners |
| :--- | :--- | :--- | :--- | :--- |
| `.env.example` | `content` | S1 added `ANTHROPIC_API_KEY`, `TG_EXTRACTION_MODEL`, `TG_PG_URL`; S2 added harness/auth env vars | Union both sets of env vars with clear section headers | Hiệp (S2) + An (S1) |
| `apps/backend/app/api/v1/endpoints/web.py` | `content` | S1 added Trusted Boundary (`ClientTransactionSubmission`), Payment Request APIs & hybrid DI; S3 added `/evaluate`; S2 added RBAC auth, `/waivers`, TradeGuard AI UI V2 routes | Keep S1 Trusted Boundary & Payment Request ingress + S3 `/evaluate` + S2 RBAC/waivers/UI routes | Hiệp (S2) + An (S1) + Thành (S3) |
| `apps/backend/app/harness/__init__.py` | `add/add` | S3 created minimal harness exports for `agent_loop`; S2 created full `harness` package | Re-export unified symbols (`Limits`, `BudgetCounter`, `ExecutionBudget`, `StopReason`, `TraceWriter`) | Hiệp (S2) + Thành (S3) |
| `apps/backend/app/harness/budget.py` | `add/add` | S3 defines `Limits`, `BudgetCounter`, `NoProgressDetector`; S2 defines `ExecutionBudget`, `CircuitBreaker`, `canonical_call_signature` | Unify on S2 `ExecutionBudget` / `CircuitBreaker` and adapt S3 `agent_loop.py` (or provide compatibility wrapper) | Hiệp (S2) + Thành (S3) |
| `apps/backend/app/repositories/store.py` | `content` | S1 added `payment_requests` & `payment_history` tables; S2 added `waivers`, `audit_events`, concurrent approval lock | Merge both DDL sets and repository methods into single `RunStore` (SQLite + PostgreSQL) | Hiệp (S2) + An (S1) |
| `apps/backend/app/services/review.py` | *Semantic overlap* | Modified independently by both S2 (RBAC/waiver gate) and S4 (`NOT_ASSESSED` guard) | Merge S4 `NOT_ASSESSED` guard first, then layer S2 READY-only & waiver approval checks | Hiệp (S2) + Hợp (S4) |

### B. `origin/main` (`9959253`) + S4 (`305ed44`, Hợp) — **1 hard conflict + 3 architectural overlaps**

| File / Area | Conflict Type | Root Cause | Resolution Plan | Responsible Owners |
| :--- | :--- | :--- | :--- | :--- |
| `apps/backend/app/cli.py` | `content` | Minor CLI flag / runner updates diverged from `main` | Merge cleanly keeping V1 dev benchmark CLI untouched | Hợp (S4) |
| `apps/backend/app/schemas/transaction.py` vs `v2_contracts.py` | *Duplicate contract* | S4 added `PaymentRequest`, `PaymentHistory`, `PaidItem`, `StopReason` in `transaction.py`; S1/S3 already define `PaymentRequest`, `PaymentHistorySnapshot`, `ObligationId`, `ObligationStatus` in `v2_contracts.py` and `StopReason` in `harness/stop_reasons.py` | Establish single source of truth in `v2_contracts.py` & `harness/stop_reasons.py`; remove duplicate class definitions | Hợp (S4) + An (S1) + Thành (S3) |
| `apps/backend/app/repositories/store.py` | *Duplicate persistence* | S4 added `save_payment_request` / `find_payment_requests` on `payment_requests` table alongside S1's `PaymentRequestService` persistence | Unify on S1's tenant-scoped `payment_requests` & `payment_history` schema; expose query helper for `amount_check.py` (`RULE-036`) | An (S1) + Hợp (S4) |
| `apps/backend/app/agents/runtime/gate_bridge.py` | *Interim bridge* | Currently maps V1 `decision` + `_pending_v2_obligations` to interim gate until S4 Policy Gate lands | Replace interim mapping with direct call to S4 `app/policies/gate.py` & `app/policies/ledger.py` | Thành (S3) + Hợp (S4) |

---

## 2. Recommended Merge Order

1. **First: Merge S4 (`feature/s4`, Hợp) -> `main`** — reconcile `v2_contracts.py` vs `transaction.py`, unify `store.py` payment request/history queries, and switch `gate_bridge.py` to S4 `PolicyGate`.
2. **Second: Merge S2 (`feature/s2-harness-human-control`, Hiệp) -> `main`** — reconcile `harness/budget.py`, `store.py` (`waivers` + concurrent approval lock), `review.py`, and `web.py` (preserving S1 Trusted Boundary & S3 `/evaluate`).
3. **Third: Unblock S4-09 & Run S4-08 Live Ablation (An)** — wire the 7 `blocked_by_dependency` tests in `test_safety_suite_s4_09.py` to live S2/S4 code and execute `s4_ablation_runner.py --split holdout --live-v2` after independent holdout lock.
