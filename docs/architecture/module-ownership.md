# Module Ownership Map (S1–S5)

This document maps repository directories to the five team scopes and defines cross-scope ownership for shared interfaces.

## Primary Scope Ownership

| Scope | Owner | Core Responsibility | Primary Owned Paths |
| :--- | :--- | :--- | :--- |
| **S1** | An | Data, document processing, trusted data, extraction, `SKILL-001` & `SKILL-003` | `apps/backend/app/documents/`, `apps/backend/app/domain/`, `apps/backend/app/skills/document_understanding/`, `apps/backend/app/skills/po_reconstruction/`, `datasets/` |
| **S2** | Hiệp | Harness, permissions, approval, review UI, API & infrastructure | `apps/backend/app/harness/`, `apps/backend/app/api/`, `apps/backend/app/core/`, `apps/backend/app/services/`, `apps/frontend/`, `infrastructure/`, `.github/workflows/` |
| **S3** | Thành | Agent runtime, Skills (`SKILL-007/008/011`), Experience Memory, V1.75 baseline | `apps/backend/app/agents/{runtime,providers,prompts}/`, `apps/backend/app/skills/{registry,beneficiary_investigation,exception_resolution,evidence_explanation}/`, `apps/backend/app/memory/`, `apps/backend/app/integrations/`, `evaluation/baselines/v1_75_rule_scheduler/` |
| **S4 (Rules & Ledger)** | Hợp | Business rules, Obligation Ledger, Policy Gate & deterministic engines (`S4-01..S4-06`) | `apps/backend/app/engines/`, `apps/backend/app/policies/` |
| **S4 (Eval & Safety)** | An | Independent evaluation dataset, Ablation benchmark & Regression/Safety suite (`S4-07..S4-09`, `K04`) | `apps/backend/app/evaluation/`, `evaluation/{baselines/v1_workflow,baselines/v1_5_hybrid_workflow,benchmarks,metrics,reports,scripts}/`, `apps/backend/tests/` |
| **S5** | Trân | Business and competition documentation | `docs/business/`, `docs/competition/` |

## Cross-Scope Shared Interfaces

| Shared Module | Primary Owner | Required Reviewers | Notes |
| :--- | :--- | :--- | :--- |
| **Shared Schemas** (`apps/backend/app/schemas/`) | S1 (An) | S2, S3, S4 (Hợp) | I/O contracts & validation; must remain backward-compatible with V1. |
| **API Endpoints** (`apps/backend/app/api/`) | S2 (Hiệp) | S1 (An — payloads), S4 (Hợp — readiness/findings) | Thin HTTP layer delegating to services/harness. |
| **Repositories** (`apps/backend/app/repositories/`, `migrations/`) | S1 (An) | S2 (Hiệp — approval/harness state), S4 (Hợp — obligation ledger) | Single persistence layer; avoid duplicate DB clients. |
| **V2 Tool Interfaces** (`apps/backend/app/tools/registry/`) | S3 (Thành) | S2 (Harness permission enforcement), S4 (Hợp — deterministic engine wrappers), S1 (An — document/data tools) | Single V2 Tool Registry; `app/agents/tools/registry.py` stays V1-only. |
| **Runtime Configs** (`configs/`) | S2 (Hiệp) | S3, S4 (Hợp, An) | Shared runtime config only; never duplicate Skill instructions here. |

## Preserved V1 Baseline Modules

- `apps/backend/app/agents/orchestrator/graph.py` — V1 deterministic workflow (coordinate S3/S4 before touching).
- `apps/backend/app/agents/tools/registry.py` — V1 tool allowlist.
- `apps/backend/app/agents/resolution_agent/resolution.py` — V1 resolution templates.
