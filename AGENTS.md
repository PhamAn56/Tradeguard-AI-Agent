# AGENTS.md — Development Conventions & Agent V2 Architecture Guardrails

This document defines the architecture constraints, module boundaries, scope ownership, Git workflow, and financial safety invariants for all contributors and AI Coding Agents working on **TradeGuard AI**.

## 1. Architecture Constraints

- **Modular Monolith in a Monorepo**: Backend resides in `apps/backend/`, Frontend in `apps/frontend/`. Do **not** introduce microservices, Kubernetes, distributed message brokers, or multi-agent frameworks.
- **Target V2 Architecture**: *Goal-driven Skill-based AI Agent with Controlled Harness and Continuous Improvement* (`Harness verifies — Agent investigates — Human decides`).
- **Preserve V1 Baseline**: The existing deterministic MVP V1 (`apps/backend/app/agents/orchestrator/graph.py`, `app/agents/tools/registry.py`, `app/engines/`, `app/documents/`, `app/api/v1/endpoints/web.py`) must remain executable and reproducible as the V1 benchmark baseline.
- **Clear Architectural Boundaries (No Duplication)**:
  - `app/domain/` owns business entities and domain behavior; `app/schemas/` owns input/output contracts and validation.
  - `app/skills/` is the single source of truth for Skill definitions (`skills/registry/` owns Skill discovery, metadata, and loading). Do **not** duplicate Skill definitions under `configs/` or `docs/`.
  - `app/tools/registry/` is the future V2 Tool Registry (`app/agents/tools/registry.py` is preserved as V1 only).
  - `app/engines/` owns deterministic verification algorithms; `app/policies/` owns obligation definitions, applicability, and the independent Policy Gate; `app/harness/` owns enforcement and controlled execution; `app/agents/` owns investigation and dynamic Skill selection.
- **Keep Engines & Policies LLM-Free**: Never move financial rule logic into prompts or Skill instructions.
- **Do Not Mark Scaffolds as Implemented**: Directories containing only `.gitkeep` or draft `SKILL.md` templates are planned V2 locations, not working implementations. Create detailed subpackages only when implementing the corresponding functionality.

## 2. Scope Ownership & Module Boundaries

| Scope | Owner | Primary Directories |
| :--- | :--- | :--- |
| **S1** | An | `apps/backend/app/documents/`, `apps/backend/app/domain/`, `apps/backend/app/schemas/`, `apps/backend/app/skills/document_understanding/`, `apps/backend/app/skills/po_reconstruction/`, `datasets/` |
| **S2** | Hiệp | `apps/backend/app/harness/`, `apps/backend/app/api/`, `apps/backend/app/core/`, `apps/backend/app/services/`, `apps/frontend/`, `infrastructure/`, `.github/workflows/` |
| **S3** | Thành | `apps/backend/app/agents/{runtime,providers,prompts}/`, `apps/backend/app/skills/{registry,beneficiary_investigation,exception_resolution,evidence_explanation}/`, `apps/backend/app/tools/registry/`, `apps/backend/app/memory/`, `apps/backend/app/integrations/`, `evaluation/baselines/v1_75_rule_scheduler/` |
| **S4-Rules** | Hợp | `apps/backend/app/engines/`, `apps/backend/app/policies/` |
| **S4-Eval** | An | `apps/backend/app/evaluation/`, `evaluation/{baselines/v1_workflow,benchmarks,metrics,reports,scripts}/`, `datasets/evaluation/` |
| **S5** | Trân | `docs/business/`, `docs/competition/` |

Detailed cross-scope ownership and reviewer rules: [docs/architecture/module-ownership.md](docs/architecture/module-ownership.md).

## 3. Rules for Modifying Shared Contracts

- Shared contracts live in `apps/backend/app/schemas/` (I/O contracts) and `apps/backend/app/domain/` (domain entities).
- Breaking changes to shared contracts, API endpoints, repository interfaces, or Tool interfaces require review from affected scope owners (see `docs/architecture/module-ownership.md`).
- Maintain backward compatibility with V1 tests and `datasets/evaluation/v1/` until V1 is explicitly retired.

## 4. Git Branching & PR Rules

- `main`: Protected, stable branch. Never push directly to `main` and never force-push or rewrite history.
- `develop`: Integration branch (when used).
- `feature/<scope>-<short-desc>`, `fix/<short-desc>`, `refactor/<short-desc>`: Working branches.
- Use **Conventional Commits** (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`).
- All changes must go through a Pull Request with passing CI (`.github/workflows/backend-ci.yml`).

## 5. Testing & Preservation Expectations

- Never delete or weaken existing tests or modify benchmark results to make CI pass.
- Before opening a PR, run `pytest` and `python -m app benchmark --split dev` from `apps/backend/`.
- Do not commit `.env`, API keys, credentials, or real enterprise documents. Use synthetic data only.
- Never log raw bank account numbers, IBANs, or secrets.

## 6. Financial Safety Invariants (Non-Negotiable)

1. The Agent **cannot** approve payments.
2. The Agent **cannot** transfer money.
3. The Agent **cannot** automatically send external messages or emails.
4. The Agent **cannot** modify verified supplier master data.
5. The Agent **cannot** approve PO revisions.
6. The Agent **cannot** modify financial rules or policies.
7. Mandatory verification checks must operate **independently of LLM availability**.
8. Missing mandatory verification results must **never** imply `READY`.
9. Human approval must be cryptographically/hash-bound to the relevant transaction snapshot.
10. Untrusted documents, emails, and memory must **not** alter Agent permissions or goals.
11. Experience memory must **not** replace current transaction evidence.

> **Honest Status Note**: All 11 financial safety invariants are implemented and tested on `main` across the V1 deterministic baseline, V2 Controlled Harness (`app/harness/`), Six-Obligation Ledger & independent Policy Gate (`app/policies/`), Trusted Data Boundary & Verification Snapshot (`app/domain/`), and Controlled Experience Memory (`app/memory/`, human-only provenance, `not_evidence=True`, Controller `revoke()`). Remaining **production/external gaps** are: column-level encryption-at-rest for bank account numbers, enterprise SSO/IdP beyond `TG_AUTH_MODE=strict`, Live LLM evaluation (`BLOCKED_BY_CREDENTIALS`), Independent Holdout lock (`BLOCKED_BY_INDEPENDENT_REVIEW`), and Controller policy sign-off on `INT-C07` (`BLOCKED_BY_POLICY`).
