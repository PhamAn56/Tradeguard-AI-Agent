# TradeGuard AI

**AI-powered pre-payment document verification and risk-investigation agent for cross-border SME trade.**

Developed by **Team NovaCore** for the **Hong Kong AI Agents Challenge** *(Designated Track — Finance & Business, Scenario 2: Document and Repetitive Workflow Automation · Participant Ref: `AC-BF-1056`)*.

> **Core Architecture Principle:** *Harness verifies. Agent investigates. Human decides.*

TradeGuard AI sits directly before a cross-border Telegraphic Transfer (T/T) is approved. Deterministic rules verify six payment obligations first; when a discrepancy or missing document appears, a skill-scoped AI agent investigates and prepares evidence-backed tasks and drafts inside strict code guardrails; an authorized Finance Manager or CFO makes the final decision. TradeGuard AI **never transfers funds, never approves payments autonomously, never sends external emails automatically, and never overwrites verified supplier master data**.

---

## System Architecture

TradeGuard AI is built as a **Modular Monolith** in a single monorepo (Python 3.12 / FastAPI backend, SQLite & PostgreSQL 16 persistence, Tesseract OCR, and a bilingual EN/VI web workspace).

```text
Documents & Emails (PDF, XLSX, Scan, EML)
   │
   ▼
[1] Document Intelligence & Trust Boundary  (app/documents/, app/domain/, app/schemas/)
    • Deterministic parsers (pdfplumber, openpyxl, Tesseract OCR, sanitized .eml)
    • Optional Hybrid Extraction (TG_EXTRACTION_MODEL) gated by field-level grounding
    • Versioned Verification Snapshot (fingerprints docs, master data, history, policy)
   │
   ▼
[2] Deterministic Verification & Policy Gate  (app/engines/, app/policies/)  — 100% LLM-free
    • 6 payment obligations (29 deterministic checks):
      OBL-PR (1) · OBL-BASE (2) · OBL-COM (9) · OBL-SHP (8) · OBL-AMT (4) · OBL-BEN (5)
    • 4 gate outcomes: READY | NEEDS_REVIEW | BLOCKED | NOT_ASSESSED (fail-closed)
    • If READY → Agent is skipped (0 model calls)
   │
   ▼  (Only when an obligation is open)
[3] Goal-Driven Skill-Based Agent  (app/agents/, app/skills/, app/tools/, app/memory/)
    • Progressive skill loading: SKILL-001 (Document Understanding), SKILL-003 (PO Reconstruction),
      SKILL-007 (Beneficiary Investigation), SKILL-008 (Exception Resolution), SKILL-011 (Evidence Explanation)
    • Runs live LLM when configured, or deterministic rule scheduler fallback (V1.75) offline
    • Controlled Experience Memory (L1/L2): human-only provenance, marked not_evidence, Controller-revocable
   │
   ▼  (Every tool call intercepted)
[4] Controlled Agent Harness  (app/harness/)  — 100% LLM-free
    • Active-skill tool allowlist & permanent block on 6 forbidden actions
    • Pre-call & post-call budgets (configs/harness.json): 12 steps, 20 tool calls, 60s, 100k tokens, $0.50 est., 3 identical calls
    • Prompt-injection screening, tenant/snapshot evidence validation, redacted audit trail
   │
   ▼
[5] Human-in-the-Loop Control & Approval  (app/services/, app/api/, apps/frontend/static/)
    • Separation of duties: AP & Controller cannot approve; >US$50,000 requires 2 distinct approvers (Finance Manager + CFO)
    • Approval is cryptographically hash-bound to the exact Verification Snapshot
    • Any document revision or master-data change invalidates the snapshot and requires re-verification
```

### Non-Negotiable Financial Safety Boundaries
The Agent is permanently barred from:
1. Approving payments (`approve_payment`)
2. Transferring funds (`transfer_money`)
3. Sending external emails or messages (`send_external_email`)
4. Modifying verified supplier master data (`modify_master_data`)
5. Approving PO revisions (`approve_po_revision`)
6. Modifying financial rules or policies (`modify_rules`)

---

## Quickstart

### Option 1: Docker Compose (Recommended — Full Stack with PostgreSQL 16 & Tesseract OCR)

```bash
cp .env.example .env
# Set POSTGRES_PASSWORD in .env (and optionally ANTHROPIC_API_KEY for live LLM mode)
docker compose -f infrastructure/docker/docker-compose.yml --env-file .env up --build -d
```

Open **http://localhost:8000** (supports both **English** and **Vietnamese** via the language switcher).
See [docs/competition/judge-quickstart.md](docs/competition/judge-quickstart.md) for a step-by-step walkthrough of all 4 demo scenarios.

### Option 2: Local Python Environment (SQLite)

```bash
cd apps/backend
pip install -e ".[dev]"
python -m app serve --seed          # http://127.0.0.1:8000
```

To enable live Claude LLM/VLM calls for Hybrid Extraction and Agent Investigation:

```bash
pip install -e ".[dev,agent]"
export ANTHROPIC_API_KEY="sk-ant-..."
export TG_AGENT_MODEL="claude-sonnet-4-6"            # optional
export TG_EXTRACTION_MODEL="claude-haiku-4-5-20251001"  # optional
```

---

## Four Built-In Demo Scenarios (Synthetic Data)

All demo bundles live in `datasets/synthetic/` (100% synthetic — no real enterprise documents):

| Case | Scenario | Policy Gate Outcome | System Behavior |
| :--- | :--- | :---: | :--- |
| **Case 1** | Clean payment (all documents match, history confirmed) | `READY` | All 6 obligations pass; Agent is skipped (0 model calls); Finance Manager can approve. |
| **Case 2** | PO / Invoice price mismatch with amendment email | `BLOCKED` | Flags `OBL-COM` / `OBL-SHP`; Agent compares PO revisions, locates the email, and assigns tasks to Purchasing (Merchandiser) and Forwarder. |
| **Case 3** | Suspicious beneficiary bank-account change (BEC) | `BLOCKED` | Flags critical `OBL-BEN` findings (non-waivable); Agent strips attacker links/phones, creates an AP callback task using the verified master phone only, and keeps approval locked. |
| **Case 4** | Missing Bill of Lading → upload revision → re-verify | `NOT_ASSESSED` → `READY` | Missing evidence never defaults to `READY`; uploading the B/L creates a new snapshot, supersedes the old run, and re-verifies all 6 obligations. |

---

## Verification, Tests & Benchmarks

Run the full verification suite from `apps/backend/`:

```bash
# Unit, integration, financial safety, and Playwright UI tests
pytest -q

# V1 deterministic baseline benchmark (N = 68 dev cases)
python -m app benchmark --split dev

# Offline three-tier ablation (V1 vs V1.75 vs V2 mocked; isolated output by default)
python -m app.evaluation.s4_ablation_runner --split dev

# Document Intelligence benchmark (deterministic + Tesseract OCR; add --live with API key)
python -m app.evaluation.s1_doc_eval
```

### Verified Results (Code Release `a683fec` · CI Run [`52453651090`](https://github.com/PhamAn56/Tradeguard-AI-Agent/actions/runs/52453651090))

| Suite / Tier | Scope & Mode | Measured Result |
| :--- | :--- | :--- |
| **CI Test Suite** | GitHub Actions (SQLite + PG16 + Tesseract + Chromium) | **1,380 passed, 1 skipped** *(live-key test)*, **0 failed** |
| **Financial Safety Suite** | 11 safety invariants (`test_safety_suite_s4_09.py`) | **25 / 25 passed** |
| **PostgreSQL 16 Concurrency** | Multi-connection approval CAS, snapshot & history atomicity | **35 / 35 passed** |
| **Docker Clean Environment** | Fresh PostgreSQL 16 volume per pass (`smoke_s2.py`) | **3 / 3 consecutive passes** (`0.49–0.64s`/case, offline) |
| **V1 Baseline Benchmark** | `N = 68` dev cases (1,786 rule opportunities, deterministic) | Precision **1.0** · Recall **1.0** · FPR **0.0** · **0** critical misses |
| **Tier B Policy Gate** | `N = 10` dev cases (deterministic) | **0** Unsafe READY · **0** Critical Misses · **100%** Obligation Completeness · Gate Acc `60%` (`6/10` — 4 fail-closed rulings awaiting Finance Controller policy sign-off) |
| **Tier C Investigation** | `N = 8` non-READY cases (`2.2.0-tier-c-semantic`) | V1 `12.5%` (`1/8`) · V1.75 `37.5%` (`3/8`) · V2 Mocked `0.0%` (`0/8`, harness stub only) · `100%` valid evidence |

### Current Scope & Known Limitations
- **Live LLM evaluation:** Production Claude benchmarks (Tier A unseen-layout/scan extraction, Tier C live V2 vs. V1.75, Experience Memory A/B) require a live `ANTHROPIC_API_KEY` and are not yet measured on `main`. *(A preliminary live run on `Gemini 3.5 flash-lite` was tested separately on experimental branch `feature/s3-gemini-provider`: `20.8%` semantic quality, `0` unsafe READY, `0` critical misses.)*
- **Independent holdout (`N = 20`):** Candidate holdout fixtures remain unlocked pending external domain reviewer sign-off.
- **Deployment scope:** Reproducible local Docker prototype with synthetic data; public HTTPS/SSO, column-level bank-account encryption at rest, and read-only ERP connectors are planned for shadow-mode pilot deployment.

---

## Repository Structure

```text
Tradeguard-AI-Agent/
├── .github/workflows/          # CI pipeline (SQLite, PostgreSQL 16, Tesseract, Playwright Chromium, AST boundary audit)
├── apps/
│   ├── backend/
│   │   ├── app/
│   │   │   ├── api/            # FastAPI REST endpoints (Payment Requests, Ledger, Review, Waivers, Memory)
│   │   │   ├── core/           # Auth (demo/strict), config, redaction, shared provider types
│   │   │   ├── domain/         # Trust boundary, PaymentRequestService, VerificationSnapshot, repository ports
│   │   │   ├── schemas/        # Pydantic V1/V2 contracts and canonical StopReason definitions
│   │   │   ├── documents/      # PDF/XLSX/OCR/EML parsers, Hybrid Extraction, cache, field-level grounding
│   │   │   ├── engines/        # 100% LLM-free deterministic verification engines
│   │   │   ├── policies/       # 6-Obligation Ledger, fail-closed Policy Gate, canonical rule catalog
│   │   │   ├── harness/        # Permission checks, budgets, circuit breaker, guardrails, redacted audit log
│   │   │   ├── agents/         # Agent runtime loop, providers, prompts, V1 workflow baseline
│   │   │   ├── skills/         # Progressive skill loader and SKILL-001/003/007/008/011 definitions
│   │   │   ├── tools/          # V2 Tool Registry and ledger-scoped case tools
│   │   │   ├── memory/         # Controlled Experience Memory (L1/L2, human-only write, Controller revoke)
│   │   │   ├── services/       # Approval gate, batch ingestion, human-control actions
│   │   │   ├── repositories/   # SQLite & PostgreSQL 16 RunStore (atomic writes & advisory locks)
│   │   │   └── evaluation/     # V1 benchmark, Tier A doc eval, Tier B/C ablation runner, output guard
│   │   ├── tests/              # Unit, integration, concurrency, safety, and Playwright browser tests
│   │   └── pyproject.toml
│   └── frontend/
│       └── static/             # Bilingual EN/VI Payment Verification, Ledger & AI Control Log workspace
├── configs/                    # Harness budget, forbidden actions & guardrail limits (harness.json)
├── datasets/                   # Synthetic demo bundles (PDF, XLSX, EML, master data) & evaluation splits
├── docs/                       # System architecture, ADRs, judge quickstart, originality disclosure
├── evaluation/                 # Baselines (V1, V1.75) and reproducible evaluation reports
└── infrastructure/             # Dockerfile, docker-compose.yml (PostgreSQL 16 + Tesseract), clean-start smoke test
```

---

## Key Documentation

- **Judge Quickstart (Local Docker):** [docs/competition/judge-quickstart.md](docs/competition/judge-quickstart.md)
- **System Architecture:** [docs/architecture/final-system-architecture.md](docs/architecture/final-system-architecture.md)
- **Shared Contracts:** [docs/architecture/shared-contracts.md](docs/architecture/shared-contracts.md)
- **Originality & Resource Disclosure:** [docs/competition/originality-disclosure.md](docs/competition/originality-disclosure.md)
- **Evaluation Scorecard & Verdict:** [evaluation/reports/competition-final-acceptance/FINAL_RELEASE_VERDICT.md](evaluation/reports/competition-final-acceptance/FINAL_RELEASE_VERDICT.md)
- **Architecture & Safety Guardrails:** [AGENTS.md](AGENTS.md)

---

## Team NovaCore

- **Phạm An** — Team Lead · Document & Data Intelligence, Shared Contracts, Evaluation & Integration
- **Nguyễn Mạnh Hiệp** — Harness & UI, Video Lead · Agent Harness, Human Approval Controls, Web UI, Docker & CI
- **Nguyễn Ngọc Thành** — Agent Engineer · Agent Runtime, Skills & Tools, Experience Memory
- **Vũ Hợp** — Policy & Safety Engineer · Deterministic Policy Gate, Six-Obligation Ledger, Rule Catalog
- **Nguyễn Hoàng Bảo Trân** — Proposal Lead · Business Model & ROI, Market Evidence, Go-to-Market & Proposal Design
