# TradeGuard AI — Originality, Resource & AI Disclosure

**Team:** NovaCore · **Repository:** `https://github.com/PhamAn56/Tradeguard-AI-Agent` · **Date:** 2026-12-22

---

## 1. Originality Statement
All application architecture, deterministic verification engines (`app/engines/`), Six-Obligation Ledger & Policy Gate (`app/policies/`), Controlled Agent Harness (`app/harness/`), Goal-Driven Skill Runtime (`app/agents/runtime/`, `app/skills/`), Document Grounding pipeline (`app/documents/`), Controlled Experience Memory (`app/memory/`), Three-Tier Evaluation Framework (`app/evaluation/`), and bilingual VI/EN web UI (`apps/frontend/static/`) were designed and authored by Team NovaCore specifically for TradeGuard AI.

## 2. Open-Source Libraries & External Infrastructure
| Component | License / Role | Usage in TradeGuard AI |
| :--- | :--- | :--- |
| Python 3.12, FastAPI, Uvicorn, Pydantic | Open Source | Backend Modular Monolith API & schema validation |
| SQLite / PostgreSQL 16 (`psycopg`) | Open Source | Transactional persistence, row-level locking, audit trails |
| Tesseract OCR (`pytesseract`), `pypdf`, `openpyxl`, `Pillow`, `reportlab` | Open Source | Deterministic PDF/Excel parsing, OCR, synthetic PDF rendering |
| `pytest`, `playwright` (Chromium) | Open Source | Automated unit, integration, safety, and browser XSS testing |
| Anthropic Python SDK (optional extra) | Commercial API | Optional live LLM provider for hybrid extraction & V2 investigation (`ANTHROPIC_API_KEY`) |

## 3. Data & Privacy Disclosure
- **100% Synthetic Data:** All fixtures (`datasets/synthetic/`), V1 evaluation sets (`datasets/evaluation/v1/`), and V2 candidate sets (`datasets/evaluation/v2_candidate/`) are synthetic trade transactions created for testing and benchmarking.
- **No Real Enterprise Documents:** Zero real customer invoices, real bank account numbers, real IBANs, or confidential trade records are stored in this repository or sent to external LLM APIs.

## 4. AI / LLM Role & Honest Limitations
- **Deterministic Core:** Financial verification (`app/engines/`, `app/policies/`) does **not** use any LLM.
- **Agent Investigation:** Optional live Claude integration via `AnthropicProvider` (`app/agents/providers/anthropic_provider.py`). When `ANTHROPIC_API_KEY` is absent, the runtime falls back cleanly to `V1.75` (`RuleSchedulerProvider`) and labels `provider_mode="deterministic_fallback"`.
- **Unverified Items Disclosed Transparently:**
  1. Live LLM benchmarks (Tier A extraction, Tier C V2 vs V1.75, Experience Memory A/B) are currently `BLOCKED_BY_CREDENTIALS`.
  2. The 20-case holdout candidate dataset remains `candidate_pending_independent_review` (not self-locked by developers).
  3. Default Docker Compose launches in `TG_AUTH_MODE=demo` for local evaluation; production deployments require `TG_AUTH_MODE=strict` (or enterprise IdP/SSO) and column-level bank account encryption.
  4. Full limitations list: [`evaluation/reports/known_limitations.md`](../../evaluation/reports/known_limitations.md).
