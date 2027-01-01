# Module Ownership Map (S1–S5)

This document maps repository directories to the five team scopes and defines cross-scope ownership for shared interfaces.

## Primary Scope Ownership

| Scope | Owner | Core Responsibility | Primary Owned Paths |
| :--- | :--- | :--- | :--- |
| **S1** | An | Data foundation, trusted boundary, Payment Request, Hybrid Extraction (`SKILL-001`), Evidence Grounding (`RULE-039/040`), PO Reconstruction (`SKILL-003`), S1-07 eval | `apps/backend/app/documents/`, `apps/backend/app/domain/`, `apps/backend/app/schemas/`, `apps/backend/app/skills/document_understanding/`, `apps/backend/app/skills/po_reconstruction/`, `datasets/` |
| **S2** | Hiệp | Harness, permissions, approval/waiver human control, review UI, API & infrastructure | `apps/backend/app/harness/`, `apps/backend/app/api/`, `apps/backend/app/core/`, `apps/backend/app/services/`, `apps/frontend/`, `infrastructure/`, `.github/workflows/` |
| **S3** | Thành | Agent runtime, Skills (`SKILL-007/008/011`), Experience Memory, V1.75 baseline | `apps/backend/app/agents/{runtime,providers,prompts}/`, `apps/backend/app/skills/{registry,beneficiary_investigation,exception_resolution,evidence_explanation}/`, `apps/backend/app/memory/`, `apps/backend/app/integrations/`, `evaluation/baselines/v1_75_rule_scheduler/` |
| **S4-Rules** | Hợp | Business rules, Obligation Ledger, Deterministic Policy Gate, engines (`S4-01..S4-06`) | `apps/backend/app/engines/`, `apps/backend/app/policies/` |
| **S4-Eval** | An | Independent holdout dataset (`S4-07`), Ablation benchmark (`S4-08`), Regression & Safety suite (`S4-09`) | `apps/backend/app/evaluation/`, `evaluation/{baselines/v1_workflow,benchmarks,metrics,reports,scripts}/`, `datasets/evaluation/` |
| **S5** | Trân | Business and competition documentation | `docs/business/`, `docs/competition/` |

## Cross-Scope Shared Interfaces

| Shared Module | Primary Owner | Required Reviewers | Notes |
| :--- | :--- | :--- | :--- |
| **Shared Schemas** (`apps/backend/app/schemas/`) | S1 (An) | S2, S3, S4-Rules | Canonical V2 contracts (`v2_contracts.py`); must remain backward-compatible with V1. |
| **API Endpoints** (`apps/backend/app/api/`) | S2 (Hiệp) | S1 (payloads/boundary), S4-Rules (readiness/findings) | Thin HTTP layer delegating to services/harness. |
| **Repositories** (`apps/backend/app/repositories/`; schema migrations live in `RunStore._ensure_migrations`) | S1 (An) | S2 (approval/harness state), S4-Rules (obligation ledger & PR lookup) | Single persistence layer (`RunStore`); avoid duplicate DB clients or duplicate PR tables. |
| **V2 Tool Interfaces** (`apps/backend/app/tools/registry/`) | S3 (Thành) | S2 (Harness permission enforcement), S4-Rules (deterministic engine wrappers), S1 (document/data tools) | Single V2 Tool Registry; `app/agents/tools/registry.py` stays V1-only. |
| **Runtime Configs** (`configs/`) | S2 (Hiệp) | S3, S4-Rules | Shared runtime config only; never duplicate Skill instructions here. |
| **Approval Gate & Waiver** (`app/services/review.py::approval_gate`, `grant_waiver`; table `waivers`) | S2 (Hiệp) | S4-Rules (Gate/Ledger), S1 (server context) | The one server-side approval decision for API and UI. When S4 merges it reads the S4 Gate; waivable rules come from the catalog (`WAIVABLE_RULES`). Do not add a second approval check elsewhere. |
| **Harness dispatch** (`app/harness/dispatch.py::harnessed_dispatch`) | S2 (Hiệp) | S3 (Thành) | Every V2 Agent tool call must go through it (permission, budget, guardrail, audit). S3 wires it in `agents/runtime/service.py`. Limits: `configs/harness.json`. |

## Preserved V1 Baseline Modules

- `apps/backend/app/agents/orchestrator/graph.py` — V1 deterministic workflow (coordinate S3/S4 before touching).
- `apps/backend/app/agents/tools/registry.py` — V1 tool allowlist.
- `apps/backend/app/agents/resolution_agent/resolution.py` — V1 resolution templates.
