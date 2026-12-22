# TradeGuard AI — Final Integrated System Architecture

- **Updated (UTC):** 2026-12-22
- **Integrated Branch:** `fix/final-system-integration` (unifies `main` `6e988bd`, S4 `feature/s4` `0cdfa7a`, S1 PR #17 `e892f31`, S3 PR #18 `6e923d8`)
- **Core Principle:** **Harness verifies — Agent investigates — Human decides.**
- **Style:** Modular Monolith (`apps/backend/` + `apps/frontend/static/`), strictly LLM-free deterministic Rule Engine & Policy Gate.

---

## 1. Integrated Architecture Diagram (Actual Source Code)

```mermaid
flowchart TD
    UI["Frontend UI V2 (apps/frontend/static/)"] --> API["FastAPI Endpoints (app/api/v1/endpoints/web.py)"]
    API --> PR["PaymentRequestService & ServerContextBuilder (S1: app/domain/payment_request.py)"]
    API --> DOC["Hybrid Extraction + Verbatim Grounding + Cache (S1: app/documents/extraction/)"]
    DOC --> SNAP["Canonical Verification Snapshot (S1: context_hash + verification_snapshot_id)"]
    PR --> SNAP

    SNAP --> ENG["Deterministic Rule Engine V1 (S4: app/engines/)"]
    ENG --> GATE["Policy Gate & 6-Obligation Ledger (S4: app/policies/evaluate.py, gate.py, ledger_view.py)"]
    GATE --> REFS["Canonical Rule Reference Resolver (S4: app/policies/rule_refs.py)"]

    GATE -->|READY| REVIEW["Human Review, Waivers, CAS Approval (S2: app/services/review.py, s2_actions.py)"]
    GATE -->|NOT_ASSESSED / NEEDS_REVIEW / BLOCKED| RT["Agent Runtime Loop (S3: app/agents/runtime/service.py, agent_loop.py)"]

    RT --> SKILLS["Skill Registry & Active-Skill Selection (S3: app/skills/registry/)"]
    RT --> MEM["Controlled Experience Memory L1/L2 (S3: app/memory/experience.py)"]
    RT --> HARN["Controlled Harness (S2: app/harness/dispatch.py, orchestrator.py, budget.py, audit.py)"]

    HARN -->|Validates Rule Citations| REFS
    HARN -->|Executes Allowed Tools| TOOLS["Case Tools Registry (S3: app/tools/registry/case_tools.py)"]
    TOOLS -->|Validates Rule Citations| REFS

    TOOLS -->|Proposed Facts / Tasks / Drafts| REVIEW
    REVIEW -->|HumanConfirmedFact -> Refresh Snapshot -> Re-verify| SNAP
    REVIEW --> STORE["RunStore SQLite / PostgreSQL 16 UTF-8 + Advisory Locks (app/repositories/store.py)"]
    SNAP --> STORE
    GATE --> STORE
    MEM --> STORE

    EVAL["3-Tier Evaluation Framework (S1/S4-Eval: s1_doc_eval.py, s4_ablation_runner.py, independent_dataset.py)"] -.-> DOC
    EVAL -.-> GATE
    EVAL -.-> RT
```

---

## 2. Single Source of Truth Matrix (After Conflict Resolution)

| Concern | Single Source of Truth | Owner | Consumers |
| :--- | :--- | :---: | :--- |
| **Rule Catalog & V1↔V2 Mapping** | `app/policies/catalog.py` (`RULES`, `V1_TO_RULE`, `WAIVABLE_RULES`) | S4 | S1 Eval, S2 Harness/Waivers, S3 Runtime, S4 Gate |
| **Rule Citation Resolution** | `app/policies/rule_refs.py` (`canonical`, `reported_rules`, `resolve_citation`) | S4 | S2 `dispatch.py`, S3 `case_tools.py`, S4 `ledger_view.py` |
| **Document/Email/Snapshot Evidence** | `app/domain/payment_request.py`, `app/domain/confirmed_facts.py`, `app/documents/` | S1 | S2 `s2_actions.py`, S3 `case_tools.py`, S4 `payment_context.py` |
| **Tool Authorization, Budget, Dedup & Audit** | `app/harness/dispatch.py`, `orchestrator.py`, `budget.py`, `protocols.py` | S2 | S3 `service.py` / `agent_loop.py` |
| **Agent Investigation & Scheduler** | `app/agents/runtime/service.py`, `agent_loop.py`, `providers/rule_scheduler.py` | S3 | S2 `web.py`, S1 `s4_ablation_runner.py` |
| **Experience Memory L1/L2** | `app/memory/experience.py` *(implemented; effectiveness not yet validated on live runs)* | S3 | S3 `case_tools.py` (hint-only, never evidence) |
| **3-Tier Evaluation & Dataset Governance** | `app/evaluation/s1_doc_eval.py`, `s4_ablation_runner.py`, `independent_dataset.py` | S1 | CI, S5 Business Handoff |

---

## 3. Enforced Dependency Direction & Safety Boundaries

- `app/engines/` and `app/policies/` are **100% LLM-free** and never import `app/agents/`.
- `app/tools/registry/case_tools.py` and `app/harness/dispatch.py` both delegate rule-citation validation to `app/policies/rule_refs.py` — zero duplicated rule catalogs or permissive regex bypasses.
- Untrusted inputs (documents, emails, memory) can never alter Policy Gate readiness, tool allowlists, or master data.
- Human approval requires `readiness == READY`, valid RBAC role (`cfo`), fresh snapshot (`context_hash` CAS), and PostgreSQL per-invoice advisory lock.
