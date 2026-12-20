# TradeGuard AI

Developed by **Team NovaCore**.

**Cross-border Transaction & Payment Risk Agent** for pre-payment verification of international T/T payments between Hong Kong buyers and Vietnamese suppliers (Hong Kong AI Agents Challenge).

> **Core Architecture Principle (BRD v1.3):** *Harness verifies — Agent investigates — Human decides.*

---

## Current Implementation Status

### Merged on `main` (CI Passing: 210 passed, 13 skipped local / full PG16 + Tesseract OCR on CI)

- **MVP V1 Baseline (`PR #1`):** End-to-end deterministic workflow (`core-agent-v1.0`) — PDF/OCR/Excel extraction, transaction assembly, deterministic verification engines (E01–E04), tool allowlist, resolution task & email templates, human review service, SQLite/PostgreSQL persistence, interim review UI, and 102-case V1 synthetic benchmark (`68 dev` + `34 holdout`: `P=1.0`, `R=1.0`, `FPR=0.0`, `0 critical misses`).
- **S3 — Agent Runtime & Investigation Skills (`PR #3`, Thành):** Goal-driven tool-use agent loop (`app/agents/runtime/`), Skill Registry (`SKILL-007`, `SKILL-008`, `SKILL-011`), Tool Registry (`app/tools/registry/case_tools.py`), Anthropic provider abstraction, V1.75 rule-based scheduler baseline, and `/api/runs/{run_id}/evaluate` & `/explain` APIs.
- **S1 — Data Foundation & Document Intelligence (`PR #5` & `PR #6`, An):**
  - Shared V2 Contracts (`app/schemas/v2_contracts.py`: `PaymentRequest`, `GroundedField`, `ObligationRecord`, `SkillResult`, `TraceEvent`) using `Decimal` for money and `None` for missing values.
  - **Trusted Data Boundary (`S1-02`, `BUG-01`/`BUG-03`):** Strict allowlist ingress (`ClientTransactionSubmission`, `extra="forbid"`) rejecting client-supplied approvals, verified beneficiaries, payment history, policy, and trust metadata.
  - **Payment Request Foundation & Server Context Builder (`S1-03`):** Tenant-isolated `PaymentRequest` persistence, idempotency conflict protection, explicit `UNKNOWN` vs `CONFIRMED_NONE` vs `RECORDED` payment history, and stale-context hash detection.
  - **Hybrid Document Extraction (`S1-04`, `SKILL-001`):** Parser/OCR-first with selective LLM/VLM fallback, tenant-isolated `ExtractionCache`, pre-call budget guard, and anti-anchoring (`RULE-040`).
  - **Evidence Grounding (`S1-05`, `RULE-039`/`040`):** Independent verification of critical fields and line items against system-read document text; ungrounded values are quarantined (`grounded=False, abstained=True`) and cannot reach `READY`.
  - **PO Reconstruction (`S1-06`, `SKILL-003`):** Full PO `version_history`, separation of upload `document_version` vs business `po_revision`, tampering detection, and `unapproved_pending_human` proposals.
- **S4-Eval — Evaluation & Safety Infrastructure (`PR #6`, An):**
  - Reproducible S1-07 Document Intelligence evaluation (`app/evaluation/s1_doc_eval.py`).
  - S4-07 Independent Dataset Infrastructure (`datasets/evaluation/v2_candidate/`: 10 dev + 20 holdout candidate cases, `candidate_pending_independent_review`, LF SHA-256 manifest, strict `RuntimeCaseInput` vs `CaseGroundTruth` separation).
  - S4-08 Executable Ablation Benchmark (`app/evaluation/s4_ablation_runner.py`: unified `V1`, `V1.75`, and `V2` adapters with zero ground-truth leakage).
  - S4-09 Consolidated Financial Safety Suite (`tests/smoke/test_safety_suite_s4_09.py`: 13 active passing checks + 7 `blocked_by_dependency` checks; the 4 S2 ones can now be enabled, 3 still await S4).
- **S2 — Harness & Human Control (Hiệp, audit fixes 19/12):** one server-side `approval_gate()` for API and UI (READY-only; `NEEDS_REVIEW` only with a valid waiver per open finding — a note/ack is not a waiver), separate waiver API (Controller, catalog-W rules only, never Critical, reason + evidence, bound to `context_hash`, expiring), re-verify of Payment Request context at approval (`409 stale_context`), concurrent approval → `409 concurrent_approval`, RBAC + two-level maker-checker (legacy no-role path can no longer skip two-level), Harness dispatch adapter `app/harness/dispatch.py`, TradeGuard AI Review UI V2, Docker + PostgreSQL 16. Details: [docs/s2-harness-human-control.md](docs/s2-harness-human-control.md).
  - **Not yet wired:** S3 must call `harnessed_dispatch` from `agents/runtime/service.py`; `approval_gate` switches to the S4 Gate when `feature/s4` merges. Until then every V2 Payment Request stays `NOT_ASSESSED` and cannot be approved (fail-closed by design).

### In Progress / Pending Integration

- **S4-Rules (`feature/s4`, Hợp — pending merge):** Obligation Ledger, Deterministic Policy Gate (`app/policies/`), and `OBL-AMT` / `RULE-036` overpayment & duplicate payment checks.
- **Final Acceptance Gates (post-merge):**
  1. Reconcile S4/S2 merge overlaps (see [evaluation/reports/integration_readiness.md](evaluation/reports/integration_readiness.md)).
  2. Unblock and pass all 7 `blocked_by_dependency` tests in S4-09 ([evaluation/reports/safety_acceptance_report.md](evaluation/reports/safety_acceptance_report.md)).
  3. Independent reviewer sign-off and lock of `datasets/evaluation/v2_candidate/` ([evaluation/reports/holdout_review_checklist.md](evaluation/reports/holdout_review_checklist.md)).
  4. Execute Live LLM S1-07 & S4-08 benchmarks with `ANTHROPIC_API_KEY` ([evaluation/reports/live_evaluation_readiness.md](evaluation/reports/live_evaluation_readiness.md)).

---

## Target Agent V2 Architecture

**Goal-driven Skill-based AI Agent with Controlled Harness and Continuous Improvement** (`TradeGuard_AI_BRD_v1.3.md`):

- **Modular Monolith** inside a single **Monorepo** (no microservices, Kubernetes, or distributed brokers).
- **Single Agent with Dynamic Skill Selection & Progressive Loading** (`apps/backend/app/agents/`, `apps/backend/app/skills/`).
- **Controlled Agent Harness** (`apps/backend/app/harness/`): permissions, execution control, budgets, stop reasons, guardrails, observability, and mandatory verification orchestration.
- **Deterministic Business Engines** (`apps/backend/app/engines/`) & **Independent Policy Gate** (`apps/backend/app/policies/`): Payment Readiness (`READY`) is computed deterministically from mandatory verification obligations — never by an LLM.
- **Human Control:** Trusted data confirmation, exception waiver, master data updates, payment approval, and feedback validation remain strictly human-controlled.

---

## Repository Structure

```text
tradeguard-ai/
├── .gitattributes              # Enforces LF line endings for evaluation JSONL & MANIFEST.json
├── .github/workflows/          # Backend CI (SQLite + PostgreSQL 16 + Tesseract OCR + dev benchmark gate)
├── apps/
│   ├── backend/
│   │   ├── app/
│   │   │   ├── api/            # [Implemented] FastAPI REST endpoints (Trusted Boundary, Payment Requests, Runs, Agent V2)
│   │   │   ├── core/           # [Implemented] Paths & shared runtime config
│   │   │   ├── domain/         # [Implemented - S1] Trust boundary, PaymentRequestService, ServerContextBuilder
│   │   │   ├── schemas/        # [Implemented - S1] V1 transaction.py + V2 v2_contracts.py
│   │   │   ├── documents/      # [Implemented - S1] Parsers, OCR, Hybrid Extraction, Cache, Evidence Grounding, Assembly
│   │   │   ├── engines/        # [Implemented V1 + S4 pending] Deterministic verification engines (E01–E04)
│   │   │   ├── agents/         # [Implemented - S3] V1 orchestrator + V2 runtime loop, gate_bridge, Anthropic/RuleScheduler providers
│   │   │   ├── harness/        # [Implemented - S2 + S3] Permissions, budgets, guardrails, audit, dispatch adapter, stop reasons, trace
│   │   │   ├── skills/         # [Implemented - S1 & S3] Registry loader + SKILL-001/003/007/008/011
│   │   │   ├── tools/          # [Implemented - S3 & S1] Tool Registry & case_tools.py
│   │   │   ├── policies/       # [In Progress on feature/s4] Obligation Ledger & Deterministic Policy Gate
│   │   │   ├── memory/         # [Scaffold] Experience & feedback memory
│   │   │   ├── services/       # [Implemented] Review & V1/V2 batch upload services
│   │   │   ├── repositories/   # [Implemented] SQLite / PostgreSQL RunStore (runs, payment_requests, payment_history)
│   │   │   └── evaluation/     # [Implemented - S1 & S4-Eval] V1 benchmark, S1-07 doc eval, S4-07 dataset, S4-08 ablation runner
│   │   ├── tests/              # [Implemented] unit/ & smoke/ (210 active tests + 7 S4-09 blocked_by_dependency)
│   │   └── pyproject.toml
│   └── frontend/
│       └── static/             # [Implemented V1; V2 UI on feature/s2] Vietnamese/English review dashboard
├── datasets/
│   ├── synthetic/              # Demo fixtures (Case 1 clean, Case 2 mismatch, Case 3 BEC)
│   └── evaluation/
│       ├── v1/                 # [Locked] 102-case V1 baseline (68 dev + 34 holdout)
│       └── v2_candidate/       # [Candidate - Pending Independent Review] 30 cases (10 dev + 20 holdout)
├── evaluation/
│   ├── baselines/              # V1, V1.5, and V1.75 rule scheduler baselines
│   └── reports/                # S1-07, S4-08 dev smoke, integration readiness, safety & holdout checklists
├── docs/                       # Architecture, BRD, module ownership, ADRs
└── infrastructure/             # Docker (Dockerfile, docker-compose.yml)
```

---

## Development Scopes & Ownership

| Scope | Owner | Architectural Ownership | Status on `main` |
| :--- | :--- | :--- | :--- |
| **S1** | **An** | Data foundation, Trusted Boundary, Payment Request, Hybrid Extraction (`SKILL-001`), Evidence Grounding (`RULE-039/040`), PO Reconstruction (`SKILL-003`), S1-07 Eval | Merged (`PR #5`, `PR #6`); live LLM eval pending `ANTHROPIC_API_KEY` |
| **S2** | **Hiệp** | Harness, permissions, READY-only approval & waiver human control, RBAC, TradeGuard AI Review UI V2, Docker | V2 review integrated on the S2 branch. See [smoke results](docs/s2-smoke.md) |
| **S3** | **Thành** | Agent Runtime, Skill Registry, Tool Registry, Investigation Skills (`SKILL-007/008/011`), V1.75 baseline | Merged (`PR #3`) |
| **S4-Rules** | **Hợp** | Financial Rules, Obligation Ledger, Deterministic Policy Gate, `OBL-AMT` / `RULE-036` checks | Ready on `feature/s4` (pending merge) |
| **S4-Eval** | **An** | Independent Holdout Dataset (`S4-07`), Executable Ablation Benchmark (`S4-08`), Consolidated Safety Suite (`S4-09`) | Merged (`PR #6`); final live & post-merge acceptance pending |
| **S5** | **Trân** | Business case, ROI & Unit Economics, contest deck & demo narrative | Ongoing |

See [docs/architecture/module-ownership.md](docs/architecture/module-ownership.md), [AGENTS.md](AGENTS.md), and [docs/decisions/ADR-001-agent-v2-repository-structure.md](docs/decisions/ADR-001-agent-v2-repository-structure.md).

---

## Quickstart & Running Locally

### 1. Install & Serve Backend

```bash
cd apps/backend
pip install -e ".[dev]"
python -m app serve --seed          # http://127.0.0.1:8000
```

To enable Live Claude LLM/VLM (Hybrid Extraction `SKILL-001` & Agent V2):

```bash
pip install -e ".[dev,agent]"
export ANTHROPIC_API_KEY="sk-ant-..."
export TG_EXTRACTION_MODEL="claude-haiku-4-5-20251001"   # optional
```

### 2. Run Tests & V1 Baseline Benchmark

```bash
cd apps/backend
pytest -q
python -m app benchmark --split dev
```

### 3. Run Agent V2 / V1.75 Investigation

```bash
cd apps/backend
# Offline V1.75 deterministic scheduler (no API key needed)
python -m app agent ../../datasets/synthetic/case3_beneficiary_change.json --explain ap

# Live Agent V2 (requires ANTHROPIC_API_KEY + 'agent' extra)
python -m app agent ../../datasets/synthetic/case2_mismatch.json --variant v2

# V1.75 benchmark baseline
python ../../evaluation/baselines/v1_75_rule_scheduler/run.py --split dev
```

Key APIs:
- Payment Requests (V2 Trusted Boundary): `POST /api/payment-requests`, `GET /api/payment-requests/{id}`, `POST /api/payment-requests/{id}/documents`
- Human Control (S2; headers `X-Role`, `X-Principal-Type`, `X-Auth-Token` in strict mode): `POST /api/runs/{run_id}/review`, `POST /api/runs/{run_id}/waivers`, `POST /api/runs/{run_id}/confirm-trusted-data`, `POST /api/runs/{run_id}/feedback`, `GET /api/runs/{run_id}/harness`, `GET /api/config/ui`
- Runs & Agent Evaluation: `POST /api/runs`, `POST /api/runs/json`, `POST /api/runs/{run_id}/evaluate` (`{"variant": "v2" | "v1_75"}`), `GET /api/runs/{run_id}/agent`, `GET /api/runs/{run_id}/explain?audience=ap|cfo`

### 4. Run Evaluation & Ablation Suites (S1-07 / S4-07 / S4-08)

```bash
cd apps/backend
# Validate v2_candidate dataset & LF SHA-256 checksums
python -m app.evaluation.independent_dataset

# S1-07 Document Intelligence Evaluation (add --live when ANTHROPIC_API_KEY is set)
python -m app.evaluation.s1_doc_eval

# S4-08 Ablation Benchmark (dev smoke offline; use --split holdout --live-v2 after lock + S2/S4 merge)
python -m app.evaluation.s4_ablation_runner --split dev
```

---

## Key Documentation & Reports

- **Governance & Safety Rules:** [AGENTS.md](AGENTS.md)
- **Architecture & Decisions:** [docs/architecture/tradeguard-core.md](docs/architecture/tradeguard-core.md), [ADR-001](docs/decisions/ADR-001-agent-v2-repository-structure.md), [ADR-002](docs/decisions/ADR-002-agent-runtime-and-llm.md)
- **Integration & Acceptance Reports:**
  - [Integration Readiness (S1+S2+S3+S4)](evaluation/reports/integration_readiness.md)
  - [S4-09 Safety Acceptance Report](evaluation/reports/safety_acceptance_report.md)
  - [S4-07 Holdout Review Checklist](evaluation/reports/holdout_review_checklist.md)
  - [Live Evaluation Readiness (S1-07 & S4-08)](evaluation/reports/live_evaluation_readiness.md)
  - [S1-07 Document Intelligence Report](evaluation/reports/s1_document_intelligence_report.md)
  - [S4-08 Ablation Dev Smoke Report](evaluation/reports/s4_ablation_dev_smoke.md)
