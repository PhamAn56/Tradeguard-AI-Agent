# ADR-001: Agent V2 Repository Structure

- **Status**: Accepted (Simplified Scaffold Complete; Implementation Deferred to Scopes S1–S4)
- **Date**: 2026-12-14
- **Baseline**: `origin/main` at commit `6ddf323` (merged `PR #1: feature/core-end-to-end-mvp`, `1de8092`)
- **Branch**: `refactor/agent-v2-architecture`

## Context

TradeGuard AI MVP V1 (`core-agent-v1.0`) delivers a deterministic end-to-end pre-payment verification workflow for Hong Kong–Vietnam T/T transactions. To evolve toward `TradeGuard_AI_BRD_v1.3.md` (**Goal-driven Skill-based AI Agent with Controlled Harness and Continuous Improvement**), the repository needs clear architectural boundaries for the Harness, Skills, Policy Gate, Domain models, Memory, and multi-variant evaluation (`V1`, `V1.5`, `V1.75`, `V2`) without over-scaffolding speculative empty subpackages.

## Decision

Adopt a **minimal, additive Modular Monolith restructuring** that:

1. **Preserves all existing V1 modules in place** (`app/agents/orchestrator/graph.py`, `app/agents/tools/registry.py`, `app/agents/resolution_agent/resolution.py`, `app/engines/`, `app/documents/`, `app/schemas/`, `app/services/`, `app/repositories/`, `app/evaluation/`, `apps/frontend/static/`, `infrastructure/docker/`, `datasets/synthetic/`, `datasets/evaluation/v1/`).
2. **Adds only primary V2 architectural boundaries** (20 directories total, down from an initial 75-directory draft): `app/domain/`, `app/harness/`, `app/skills/{registry,<5 skills>}/`, `app/tools/registry/`, `app/policies/`, `app/memory/`, `app/agents/{runtime,providers}/`, `configs/`, `evaluation/{baselines/{v1_workflow,v1_5_hybrid_workflow,v1_75_rule_scheduler},reports}/`, `docs/{decisions,competition}/`.
3. **Eliminates registry & resource duplication**:
   - `app/skills/registry/` owns Skill discovery, metadata, and loading (`app/skills/` is the single source of Skill definitions).
   - `app/tools/registry/` is the future V2 Tool Registry (`app/agents/tools/registry.py` remains V1).
   - No `app/agents/registry/`, `configs/skills/`, or `docs/skills/` directories.
4. **Scaffolds the five target Skills** (`SKILL-001`, `SKILL-003`, `SKILL-007`, `SKILL-008`, `SKILL-011`) with minimal `SKILL.md` contracts marked `Scaffolded (Not Implemented)`.

## Current V1 Architecture

- Deterministic pipeline: `upload → PDF/OCR/XLSX extract → normalize/assemble → parallel engines (E01–E03) → aggregate (E04) → resolution templates → human review`.
- No LLM in the decision path; interim HTML/JS UI served by FastAPI; SQLite/PostgreSQL persistence.

## Target V2 Architecture

- **Harness verifies — Agent investigates — Human decides.**
- `app/engines/` owns deterministic verification algorithms.
- `app/policies/` owns obligation definitions, applicability, and the independent Payment Readiness Gate.
- `app/harness/` owns enforcement, permissions, budgets, and controlled execution.
- `app/agents/` + `app/skills/` own investigation and dynamic Skill selection.
- `app/domain/` owns business entities and domain behavior; `app/schemas/` owns I/O contracts and validation.

## Migration Strategy

- **Phase 0 (This PR)**: Minimal additive scaffolding, Skill templates, ownership & migration docs; zero breaking changes to V1.
- **Phase 1**: S1–S4 create subpackages on demand as they implement V2 contracts, Harness, Policy Gate, and Skills while keeping V1 runnable as the `V1` baseline.
- **Phase 2**: Benchmark `V1` vs `V1.5` vs `V1.75` vs `V2` on locked holdout sets (`datasets/evaluation/v1/`).

## Known Risks & Deferred Decisions

- Temporary coexistence of V1 (`app/agents/tools/registry.py`, `app/schemas/transaction.py`) and V2 (`app/tools/registry/`, `app/domain/`) requires discipline around `docs/architecture/module-ownership.md`.
- LLM provider selection, Agent runtime framework, Obligation Ledger schema, Next.js frontend migration, auth/RBAC, and V1 bugs (`BUG-01` to `BUG-07`) are intentionally deferred to scope-specific tasks.
