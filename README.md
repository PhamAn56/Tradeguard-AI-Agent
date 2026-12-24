# TradeGuard AI

Developed by **Team NovaCore**.

**Cross-border Transaction & Payment Risk Agent** for pre-payment verification of international T/T payments between Hong Kong buyers and Vietnamese suppliers (Hong Kong AI Agents Challenge).

> **Core Architecture Principle (BRD v1.3):** *Harness verifies — Agent investigates — Human decides.*

---

## Current Implementation Status

### Integrated on `main` (Post PR #14–#24 Integration)

- **MVP V1 Baseline (Preserved):** End-to-end deterministic workflow (`core-agent-v1.0`) — PDF/OCR/Excel extraction, deterministic engines (E01–E04), V1 benchmark (`68 dev` + `34 holdout`: `P=1.0`, `R=1.0`, `FPR=0.0`, `0 critical misses`).
- **S1 — Data Foundation, Document Intelligence & Snapshot (`app/documents/`, `app/domain/`, `app/schemas/`):**
  - Canonical V2 contracts (`v2_contracts.py`, `stop_reasons.py`, `domain/ports.py`), Trusted Data Boundary (`extra="forbid"`), Payment Request lifecycle & atomic `confirm-none` payment history, Hybrid Document Extraction (`SKILL-001`), Evidence Grounding (`RULE-039/040`, `0%` hallucination FAR on dev), `.eml` untrusted email parser (`eml.py`) bound to snapshot hash, and PO Reconstruction (`SKILL-003`).
- **S2 — Controlled Harness, Human Control, UI & Docker (`app/harness/`, `app/api/`, `app/services/`, `apps/frontend/static/`, `infrastructure/`):**
  - Server-authoritative `approval_gate()` (READY-only; no legacy role bypass), scoped waivers (Controller only, never Critical), `confirm-trusted-data`, `payment-history/confirm-none`, Experience Memory review/revoke API, `harnessed_dispatch()` with canonical S4 `rule_refs`, bilingual VI/EN UI with live vs deterministic-fallback mode badges, Playwright Chromium XSS gate, and Docker Compose (`PostgreSQL 16 + Tesseract + /api/health`, `3/3` clean passes).
- **S3 — Agent Runtime, Skills, Tools & Experience Memory (`app/agents/`, `app/skills/`, `app/tools/`, `app/memory/`):**
  - Goal-driven active-skill runtime (`SKILL-001/003/007/008/011`), `BASE_TOOLS` scoping before `select_skill`, `AnthropicProvider` + `V1.75 RuleSchedulerProvider` fallback (`provider_mode` surfaced honestly), Controlled Experience Memory L1/L2 (`memory_enabled` A/B toggle, human-only provenance, `revoke()`).
- **S4-Rules — Deterministic Engines, 6-Obligation Ledger & Policy Gate (`app/engines/`, `app/policies/`):**
  - 100% LLM-free Six-Obligation Ledger (`OBL-PR`, `OBL-BASE`, `OBL-COM`, `OBL-SHP`, `OBL-AMT`, `OBL-BEN`), canonical `rule_refs.py`, `ledger_view.py`, and fail-closed `gate.py`.
- **S4-Eval — Three-Tier Evaluation & Safety Suites (`app/evaluation/`, `evaluation/reports/`):**
  - S1-07 Document Intelligence (`s1_doc_eval.py`) and S4-08 Ablation Runner (`s4_ablation_runner.py`) with isolated default output + explicit `--out-dir` / `--publish` + live-overwrite protection (`output_guard.py`).
  - Consolidated Financial Safety Suite (`test_safety_suite_s4_09.py`: **25/25 PASS**), Integrated Acceptance (`13/13`), Adaptive Agent & Hardening (`11/11`), PostgreSQL 16 Concurrency (`11/11+`), and full `pytest` (`1350+` passing tests).

### Honest External Blockers (Not Yet Completed)

1. **Live LLM Evaluation (`BLOCKED_BY_CREDENTIALS`):** `ANTHROPIC_API_KEY` + `anthropic` SDK live runs for Tier A unseen/scan extraction, Tier C V2 vs V1.75, and Memory A/B.
2. **Independent Holdout Lock (`BLOCKED_BY_INDEPENDENT_REVIEW`):** 20 candidate holdout cases in `datasets/evaluation/v2_candidate/` remain `candidate_pending_independent_review` (never self-locked by developers).
3. **Controller Policy Sign-Off (`BLOCKED_BY_POLICY`):** Formal rulings on `INT-C07` (`RULE-008`, `RULE-036 UNKNOWN`, `RULE-039`, `RULE-012–017`; dev Gate Accuracy currently `60%`, Precision `68.75%`, Recall `91.67%`, `0` Unsafe READY, `0` Critical Misses).
4. **Public HTTPS Demo & Production Hardening (`BLOCKED_BY_INFRASTRUCTURE`):** Local Docker works cleanly (`http://localhost:8000`); public server, column-level bank encryption-at-rest, and customer validation remain pending.

---

## Target Agent V2 Architecture

**Goal-driven Skill-based AI Agent with Controlled Harness and Continuous Improvement** (`TradeGuard_AI_BRD_v1.3.md`):

- **Modular Monolith** inside a single **Monorepo** (no microservices, Kubernetes, or distributed brokers).
- **Single Agent with Dynamic Skill Selection & Progressive Loading** (`apps/backend/app/agents/`, `apps/backend/app/skills/`).
- **Controlled Agent Harness** (`apps/backend/app/harness/`): permissions, execution control, budgets, stop reasons, guardrails, observability, and mandatory verification orchestration.
- **Deterministic Business Engines** (`apps/backend/app/engines/`) & **Independent Policy Gate** (`app/policies/`): Payment Readiness (`READY`) is computed deterministically from mandatory verification obligations — never by an LLM.
- **Human Control:** Trusted data confirmation, exception waiver, payment history confirmation, master data updates, payment approval, and memory revocation remain strictly human-controlled.

---

## Repository Structure

```text
tradeguard-ai/
├── .gitattributes              # Enforces LF line endings for evaluation JSONL & MANIFEST.json
├── .github/workflows/          # Backend CI (SQLite + PostgreSQL 16 + Tesseract OCR + Playwright XSS + V1 benchmark)
├── apps/
│   ├── backend/
│   │   ├── app/
│   │   │   ├── api/            # [Implemented] FastAPI REST endpoints (V1 legacy + V2 Payment Requests, Ledger, Review, Memory)
│   │   │   ├── core/           # [Implemented] Auth (demo/strict), config, paths, redaction, provider_types (leaf)
│   │   │   ├── domain/         # [Implemented - S1] Trust boundary, PaymentRequestService, ServerContextBuilder, ports
│   │   │   ├── schemas/        # [Implemented - S1] V1 transaction.py + V2 v2_contracts.py + canonical stop_reasons.py (leaf)
│   │   │   ├── documents/      # [Implemented - S1] Parsers (PDF/XLSX/OCR/EML), Hybrid Extraction, Cache, Evidence Grounding
│   │   │   ├── engines/        # [Implemented - S4] 100% LLM-free deterministic verification engines (E01–E04)
│   │   │   ├── agents/         # [Implemented - S3] V1 orchestrator + V2 runtime loop, gate_bridge, Anthropic/RuleScheduler
│   │   │   ├── harness/        # [Implemented - S2] Permissions, budgets, guardrails, audit, dispatch adapter, trace
│   │   │   ├── skills/         # [Implemented - S1 & S3] Registry loader + SKILL-001/003/007/008/011
│   │   │   ├── tools/          # [Implemented - S3 & S1] Tool Registry & case_tools.py (canonical S4 rule_refs)
│   │   │   ├── policies/       # [Implemented - S4] 6-Obligation Ledger, Policy Gate, Waivers, canonical rule_refs.py
│   │   │   ├── memory/         # [Implemented - S3 & S2] Controlled Experience Memory L1/L2 + Controller revoke
│   │   │   ├── services/       # [Implemented - S2] Review, V1/V2 batch upload, human control actions
│   │   │   ├── repositories/   # [Implemented - S2] SQLite / PostgreSQL 16 RunStore (advisory locks, atomic writes)
│   │   │   └── evaluation/     # [Implemented - S1 & S4-Eval] V1 benchmark, S1-07 doc eval, S4-08 ablation, output_guard
│   │   ├── tests/              # [Implemented] unit/ & smoke/ (1350+ passing tests incl. PG16, Safety 25/25, Playwright XSS)
│   │   └── pyproject.toml
│   └── frontend/
│       └── static/             # [Implemented - S2] Bilingual VI/EN V2 Payment Request, Ledger & Agent Review UI
├── datasets/
│   ├── synthetic/              # Demo fixtures (Case 1–4 JSON, PDFs, .eml samples)
│   └── evaluation/
│       ├── v1/                 # [Locked] 102-case V1 baseline (68 dev + 34 holdout)
│       └── v2_candidate/       # [Candidate - Pending Independent Review] 30 cases (10 dev + 20 holdout)
├── evaluation/
│   ├── baselines/              # V1, V1.5, and V1.75 rule scheduler baselines
│   └── reports/                # Release scorecard, ablation, doc intel, memory A/B, safety, perf/cost, business handoff
├── docs/                       # Architecture, shared contracts, ADRs, business kit, competition submission package
└── infrastructure/             # Docker (Dockerfile, docker-compose.yml with PG16 + /api/health, smoke_s2.py)
```

---

## Development Scopes & Ownership

| Scope | Owner | Architectural Ownership | Status on `main` |
| :--- | :--- | :--- | :--- |
| **S1** | **An** | Data foundation, Trusted Boundary, Payment Request, Hybrid Extraction (`SKILL-001`), Evidence Grounding (`RULE-039/040`), EML parser, PO Reconstruction (`SKILL-003`) | Integrated on `main`; live Tier A eval `BLOCKED_BY_CREDENTIALS` |
| **S2** | **Hiệp** | Harness, permissions, READY-only approval & waiver human control, RBAC, Memory API, Review UI V2, Docker | Integrated on `main` (PR #15, #21–#23, PR #24 integration) |
| **S3** | **Thành** | Agent Runtime, Skill Registry, Tool Registry, Investigation Skills (`SKILL-007/008/011`), Experience Memory, V1.75 baseline | Integrated on `main`; live V2 & Memory A/B `BLOCKED_BY_CREDENTIALS` |
| **S4-Rules** | **Hợp** | Financial Rules, 6-Obligation Ledger, Deterministic Policy Gate, `rule_refs.py`, `OBL-AMT` / `RULE-036` | Integrated on `main`; `INT-C07` awaiting Controller sign-off |
| **S4-Eval** | **An** | Independent Dataset (`S4-07`), Ablation Runner (`S4-08`), Safety Suite (`S4-09`, `25/25`), Release Acceptance | Integrated on `main`; official holdout `BLOCKED_BY_INDEPENDENT_REVIEW` |
| **S5** | **Trân** | Business case, ROI & Unit Economics, contest deck & demo narrative (`docs/business/`, `docs/competition/`) | Handoff kit delivered; customer validation pending |

See [docs/architecture/final-system-architecture.md](docs/architecture/final-system-architecture.md), [docs/architecture/shared-contracts.md](docs/architecture/shared-contracts.md), [docs/architecture/module-ownership.md](docs/architecture/module-ownership.md), and [AGENTS.md](AGENTS.md).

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
