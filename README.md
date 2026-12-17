# TradeGuard AI

**Cross-border Transaction & Payment Risk Agent** for pre-payment verification of international T/T payments between Hong Kong buyers and Vietnamese suppliers (Hong Kong AI Agents Challenge).

## Current Implementation Status

- **Implemented (MVP V1 Baseline)**: End-to-end deterministic stateful workflow (`core-agent-v1.0`), merged into `main` at commit `6ddf323` (`PR #1: feature/core-end-to-end-mvp`). Includes PDF/OCR/Excel extraction, transaction assembly, deterministic verification engines (E01–E04), tool allowlist, resolution task & email draft templates, human review service, SQLite/PostgreSQL persistence, interim HTML/JS review UI, synthetic datasets, and benchmark harness.
- **Scaffolded Only (Target Agent V2 — Not Yet Implemented)**: Primary V2 architectural boundaries (`domain/`, `harness/`, `skills/`, `tools/registry/`, `policies/`, `memory/`, `agents/{runtime,providers}/`, `configs/`, `evaluation/baselines/`), plus five draft `SKILL.md` templates (`SKILL-001`, `SKILL-003`, `SKILL-007`, `SKILL-008`, `SKILL-011`). Detailed subpackages will be created only when their functionality is implemented.

## Target Agent V2 Architecture

**Goal-driven Skill-based AI Agent with Controlled Harness and Continuous Improvement** (`TradeGuard_AI_BRD_v1.3.md`):

> **Core Principle:** *Harness verifies — Agent investigates — Human decides.*

- **Modular Monolith** inside a single **Monorepo** (no microservices, Kubernetes, or distributed brokers).
- **Single Agent with Dynamic Skill Selection & Progressive Loading** (`apps/backend/app/agents/`, `apps/backend/app/skills/`).
- **Controlled Agent Harness** (`apps/backend/app/harness/`): permissions, execution control, budgets, state/recovery, validation, guardrails, observability, and mandatory verification orchestration.
- **Deterministic Business Engines** (`apps/backend/app/engines/`) & **Independent Policy Gate** (`apps/backend/app/policies/`): Payment Readiness is computed deterministically from valid verification obligations, never by an LLM.
- **Human Control**: Trusted data confirmation, exception waiver, master data updates, payment approval, and feedback validation remain strictly human-controlled.

## Repository Structure

```text
tradeguard-ai/
├── .github/workflows/          # [V1 Implemented] Backend CI (SQLite + PostgreSQL + dev benchmark gate)
├── apps/
│   ├── backend/
│   │   ├── app/
│   │   │   ├── api/            # [V1 Implemented] FastAPI REST endpoints & UI serving
│   │   │   ├── core/           # [V1 Implemented] Paths & shared runtime config
│   │   │   ├── domain/         # [V2 Scaffold] Business entities & domain behavior
│   │   │   ├── schemas/        # [V1 Implemented] Input/output contracts & validation
│   │   │   ├── documents/      # [V1 Implemented] Parsers, extraction, normalization
│   │   │   ├── engines/        # [V1 Implemented] Deterministic verification engines (E01–E04)
│   │   │   ├── agents/         # [V1 Implemented + V2 Scaffold] V1 orchestrator/tools/resolution + V2 runtime/providers
│   │   │   ├── harness/        # [V2 Scaffold] Execution control, permissions, budgets, guardrails, observability
│   │   │   ├── skills/         # [V2 Scaffold] registry/ + SKILL-001/003/007/008/011 SKILL.md templates
│   │   │   ├── tools/          # [V2 Scaffold] registry/ (future V2 Tool Registry)
│   │   │   ├── policies/       # [V2 Scaffold] Obligation definitions, applicability & Policy Gate
│   │   │   ├── memory/         # [V2 Scaffold] Transaction, experience & feedback memory
│   │   │   ├── services/       # [V1 Implemented] Review & batch upload services
│   │   │   ├── repositories/   # [V1 Implemented] SQLite / PostgreSQL persistence
│   │   │   ├── integrations/   # [Scaffold] External service integrations
│   │   │   └── evaluation/     # [V1 Implemented] Benchmark & synthetic dataset generators
│   │   ├── migrations/         # [Scaffold] Database schema migrations
│   │   ├── tests/              # [V1 Implemented] unit/ & smoke/ (including test_safety.py)
│   │   └── pyproject.toml
│   └── frontend/
│       ├── static/             # [V1 Implemented] Interim Vietnamese/English review dashboard
│       └── src/                # [Scaffold] Future Next.js frontend
├── configs/                    # [V2 Scaffold] Shared runtime configuration (separate from Skill instructions)
├── datasets/                   # [V1 Implemented] synthetic/, evaluation/v1/, ground_truth/
├── evaluation/                 # [V1 Docs + V2 Scaffold] baselines/{v1_workflow,v1_5_hybrid_workflow,v1_75_rule_scheduler}/, benchmarks/, metrics/, reports/, scripts/
├── docs/                       # [V1 + V2 Docs] architecture/, business/, api/, decisions/, competition/
├── infrastructure/             # [V1 Implemented] docker/ (Dockerfile, docker-compose.yml), nginx/
└── scripts/                    # Utility scripts
```

## Development Scopes

| Scope | Owner | Architectural Ownership |
| :--- | :--- | :--- |
| **S1** | Hợp | Data, document processing, trusted data, extraction, `SKILL-001` & `SKILL-003` |
| **S2** | Hiệp | Harness, permissions, approval, review UI, API & infrastructure |
| **S3** | Thành | Agent runtime, Skills (`SKILL-007/008/011`), Experience Memory & V1.75 baseline |
| **S4** | An | Business rules, Obligation Ledger, Policy Gate, engines & evaluation |
| **S5** | Trân | Business and competition documentation |

See [docs/architecture/module-ownership.md](docs/architecture/module-ownership.md) and [docs/decisions/ADR-001-agent-v2-repository-structure.md](docs/decisions/ADR-001-agent-v2-repository-structure.md) for details.

## Running the Existing MVP V1

```bash
cd apps/backend
pip install -e ".[dev]"
python -m app serve --seed          # http://127.0.0.1:8000
```

Run V1 tests and benchmark:

```bash
cd apps/backend
pytest
python -m app benchmark --split dev
```

For full V1 demo walkthroughs, Docker Compose setup, and known V1 limitations, see [docs/architecture/tradeguard-core.md](docs/architecture/tradeguard-core.md).

## Contribution & Safety Rules

See [AGENTS.md](AGENTS.md) for architecture constraints, Git branching rules, shared-contract governance, and mandatory financial safety invariants.

## Agent V2 (S3) — chạy thử

```bash
cd apps/backend
python -m app agent ../../datasets/synthetic/case3_beneficiary_change.json --explain ap      # không có key → chạy V1.75
pip install -e ".[agent]" && export ANTHROPIC_API_KEY=...                                      # bật Agent V2 (Claude)
python -m app agent ../../datasets/synthetic/case2_mismatch.json --variant v2
python ../../evaluation/baselines/v1_75_rule_scheduler/run.py --split dev                     # baseline V1.75
```

API: `POST /api/runs/{run_id}/evaluate` (`{"variant": "v2" | "v1_75"}`), `GET /api/runs/{run_id}/agent`, `GET /api/runs/{run_id}/explain?audience=ap|cfo`. Thiết kế: [ADR-002](docs/decisions/ADR-002-agent-runtime-and-llm.md).
