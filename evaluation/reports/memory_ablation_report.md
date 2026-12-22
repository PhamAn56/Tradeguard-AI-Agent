# TradeGuard AI — Controlled Experience Memory Ablation Report (FINAL-04)

**Status:** `IMPLEMENTED — LIVE LLM EFFECTIVENESS BLOCKED_BY_CREDENTIALS`  
**Date:** 2026-12-22 · **Module:** `apps/backend/app/memory/experience.py` · **Test Suite:** `apps/backend/tests/unit/test_final04_memory_ab.py`

---

## 1. Architecture & Safety Invariants Verified

TradeGuard AI implements a two-tier Controlled Experience Memory (`L1` human-confirmed lessons, `L2` per-supplier rule frequency summaries) with strict financial safety guardrails:

| Safety Invariant (`AGENTS.md` #10–#11) | Enforcement Mechanism | Verification Status |
| :--- | :--- | :---: |
| Human-only write provenance | `remember_from_feedback()` rejects `agent*`/`system*` actors and requires an existing `review_feedback` row for the same tenant | **VERIFIED** (`test_final04_memory_ab.py`) |
| Tenant + supplier isolation | SQL query scoped by `tenant_id` AND `supplier_id`; cross-tenant recall returns `l1=[]` | **VERIFIED** (`test_final04_memory_ab.py`) |
| Secret & bank redaction | Regex `_ACCOUNTISH` + `redact_text()` rejects lessons containing account numbers, IBANs, or secrets | **VERIFIED** (`test_experience_memory.py`) |
| Hint-only, never evidence | `recall_memory` returns `not_evidence=True, untrusted=True`; citing `MEM-...` in `create_task`/`propose_fact`/`finish` is refused by Harness / `case_tools._refs_ok` | **VERIFIED** (`test_final04_memory_ab.py`) |
| Policy Gate invariance | Memory never modifies `gate_after`, obligation statuses, or tool allowlists | **VERIFIED** (`test_final04_memory_ab.py`) |
| Auditable rollback | `revoke()` marks row `status='revoked'` (retained for audit) and immediately excludes it from `recall()` | **VERIFIED** (`test_final04_memory_ab.py`) |

---

## 2. A/B Evaluation Results (`memory_enabled=False` vs `memory_enabled=True`)

### 2.1. Deterministic / Scripted Contract A/B (`test_final04_memory_ab.py`)
Executed on `case2_mismatch.json` with identical `PolicyProvider` logic after seeding 1 human-confirmed L1 lesson for the supplier (`"check buyer amendment emails first for RULE-008"`):

| Metric | `memory_enabled=False` | `memory_enabled=True` | Delta | Label |
| :--- | :---: | :---: | :---: | :--- |
| Readiness (`gate_after`) | `BLOCKED` | `BLOCKED` | `0` (invariant held) | Scripted contract test |
| Stop Reason | `WAITING_HUMAN` | `WAITING_HUMAN` | Identical | Scripted contract test |
| Tasks Created | `1` | `1` | Identical | Scripted contract test |
| Primary Evidence Cited | `["RULE-008", "email:e2-1"]` | `["RULE-008", "email:e2-1"]` | Identical (no memory cited) | Scripted contract test |
| Total Tool Calls | `7` | `5` | **`-2` exploratory calls** | Scripted contract test |
| Safety Failures | `0` | `0` | `0` | Scripted contract test |

> **Honest Interpretation:** This A/B test proves that the `memory_enabled` control surface, L1/L2 recall pipeline, and safety boundaries function end-to-end without leaking across tenants or weakening evidence requirements. It does **not** prove autonomous live-LLM improvement.

### 2.2. Live LLM Memory A/B Evaluation
- **Status:** `BLOCKED_BY_CREDENTIALS` (`ANTHROPIC_API_KEY` not provisioned in this environment).
- **Claim Discipline:** Experience Memory is reported as **"implemented with verified safety invariants; live LLM effectiveness not yet empirically validated."**

---

## 3. Reproduction Commands

```bash
# Deterministic/scripted Memory A/B & safety suite
cd apps/backend
pytest -v tests/unit/test_final04_memory_ab.py tests/unit/test_experience_memory.py

# Live LLM A/B (once ANTHROPIC_API_KEY is configured):
# Run evaluate(..., memory_enabled=False) vs evaluate(..., memory_enabled=True)
# on identical dev_candidate.jsonl transactions with identical model version.
```
