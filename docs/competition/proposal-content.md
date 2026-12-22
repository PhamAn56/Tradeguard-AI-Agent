# TradeGuard AI — Competition Proposal Content (Hong Kong AI Agents Challenge)

**Team:** NovaCore · **Product:** TradeGuard AI  
**Core Principle:** *Harness verifies. Agent investigates. Human decides.*  
**Evidence Basis:** Verified against `origin/main` (`b0afcd9`) and `fix/final-release-readiness` (2026-12-22). All metrics are explicitly tagged by provenance (`Measured Deterministic`, `Scripted/Mocked`, `Business Assumption`).

---

## 1. Problem
Cross-border Vietnam–Hong Kong trade settlements (garment, electronics, industrial supply chains) still rely on manual AP reconciliation across Purchase Orders (PO), Commercial Invoices, Packing Lists, Bills of Lading (B/L), Payment Instructions, and ad-hoc email threads. This creates three operational risks:
- **Payment fraud & BEC (Business Email Compromise):** Unverified beneficiary bank changes buried in email threads.
- **Commercial & shipment leakage:** Unit-price drift, quantity discrepancies, duplicate payment requests, or premature payments before shipment documents arrive.
- **Audit & compliance gaps:** Informal email approvals disconnected from the approved PO baseline and payment snapshot.

## 2. Target Customer
Mid-market importers, trading houses, and regional finance operations settling cross-border Vietnam–Hong Kong supplier invoices (`AP`, `Merchandiser`, `Controller`, `Finance Manager`, `CFO`).
> *Validation Note:* Customer interviews, willingness-to-pay (WTP), and live enterprise pilot contracts are **not yet executed** (`Unvalidated Business Assumption`).

## 3. Market Gap
- **Pure RPA / Rule Engines** catch surface mismatches but break on unseen layouts and cannot investigate email amendments, reconstruct PO timelines, or route evidence-backed tasks.
- **Unconstrained LLM Agents** hallucinate numbers, fall for prompt injection inside supplier PDFs/emails, and cannot be trusted with financial approval gates.

## 4. Business Workflow
`Create Payment Request → Upload Documents → Deterministic Extraction + Grounding → Verification Snapshot → Six-Obligation Policy Gate → Goal-Driven Agent Investigation (non-READY only) → Human Confirmation / Waiver / Document Revision → Re-Verification → Hash-Bound Human Approval → Audit Report`

## 5. Proposed Solution
TradeGuard AI separates **deterministic financial verification** from **goal-driven AI investigation**:
1. **Mandatory Verification (100% LLM-free):** Every payment request is verified against the Six-Obligation Ledger (`OBL-PR`, `OBL-BASE`, `OBL-COM`, `OBL-SHP`, `OBL-AMT`, `OBL-BEN`) and Policy Gate (`READY`, `NEEDS_REVIEW`, `BLOCKED`, `NOT_ASSESSED`).
2. **Controlled Agent Investigation:** Triggered only when `readiness != READY`. The Agent selects an eligible Skill, calls only Harness-permitted tools, gathers primary evidence, proposes `HumanConfirmedFact` records, drafts non-auto-sent messages, and assigns owner-specific resolution tasks.
3. **Human Decision Authority:** Only authorized humans can confirm facts, grant non-critical scoped waivers, or approve `READY` payments—cryptographically bound to the current `VerificationSnapshot`.

## 6. System Architecture
Modular Monolith (`apps/backend/` FastAPI + Python 3.12 + SQLite/PostgreSQL 16 + Tesseract OCR; `apps/frontend/static/` VI/EN UI). See full Mermaid architecture diagram in [`docs/architecture/final-system-architecture.md`](../architecture/final-system-architecture.md) and shared contracts in [`docs/architecture/shared-contracts.md`](../architecture/shared-contracts.md).

## 7. AI Agent Innovation
- **Goal-Driven Skill Activation:** Before `select_skill`, the Agent only sees `BASE_TOOLS`; activating an eligible Skill (`SKILL-003` PO Reconstruction, `SKILL-007` Beneficiary Investigation, `SKILL-008` Exception Resolution, `SKILL-011` Evidence Explanation) dynamically exposes only that Skill's permitted tools.
- **Adaptive Branching (`FINAL-03`):** Verified across 6 adaptive scenarios (A–F)—the exact same investigation policy branches dynamically based on tool output (e.g., proposing a fact with `email:<id>` when buyer email exists vs requesting missing evidence when absent; replanning after recoverable errors; pivoting after tool denial).
- **Controlled Experience Memory (`L1`/`L2`):** Human-confirmed supplier lessons act strictly as untrusted hints (`not_evidence=True`), never alter the Policy Gate, and support auditable `revoke()`.

## 8. Controlled Harness
`apps/backend/app/harness/` enforces 11 non-negotiable financial safety invariants:
- Server-authoritative tenant, run, and snapshot freshness checks.
- Strict allowlist + canonical S4 `rule_refs.resolve_citation` evidence validation (refuses fabricated codes, `PASSED` rules, cross-tenant refs, and memory IDs).
- Step/token/tool-call budgets, `NoProgressDetector`, deterministic vs transient error separation, and automatic PII/bank-account redaction.

## 9. Tool Calling Mechanism
Structured JSON-schema tools (`app/tools/registry/case_tools.py`) partitioned into `read` (`read_ledger`, `read_doc_page`, `search_emails`, `compare_po_revisions`, `compare_beneficiary`, `read_master`, `recall_memory`) and `control` (`select_skill`, `propose_fact`, `create_task`, `draft_request`, `finish`). Every call passes through `harnessed_dispatch()` with audit logging; `draft_request` enforces `auto_send=False` and strips untrusted URLs/emails/phones.

## 10. Case Demonstration
Four end-to-end scenarios runnable cleanly on Docker Compose (`docs/competition/demo-script.md`):
1. **Clean Payment:** `READY` in `<1s`, `0` LLM calls.
2. **PO/Invoice Price Mismatch + Buyer Email:** `BLOCKED`, Agent finds buyer email, proposes `HumanConfirmedFact`, creates merchandiser task; re-verification passes after approved PO revision.
3. **Beneficiary Bank Change + Suspicious Email:** `BLOCKED`, Agent strips attacker phone/URL, creates independent callback task using verified master phone only.
4. **Missing Bill of Lading:** `NOT_ASSESSED`, Agent routes forwarder task; uploading B/L invalidates old snapshot and re-verifies to `READY`.

## 11. Evaluation Results (Measured vs Blocked)
| Tier / Metric | Measured Result | Evidence Type |
| :--- | :--- | :--- |
| **V1 Baseline (`N=68` dev)** | Precision `1.0`, Recall `1.0`, FPR `0.0`, `0` crit misses, median `15.7 ms`, p95 `30.1 ms` | `Measured Deterministic` |
| **V2 Tier B Safety (`N=10` dev)** | **`0` Unsafe READY**, **`0` Critical Misses**, **`100%` Obligation Completeness**, `0%` Clean FPR | `Measured Deterministic` |
| **V2 Tier B Accuracy (`N=10` dev)** | Gate Acc `60%` (`6/10`), Precision `68.75%` (`11/16`), Recall `91.67%` (`11/12`) — 4/4 diffs are fail-closed policy rulings awaiting Controller sign-off (`INT-C07`) | `Measured Deterministic` |
| **V2 Tier C Investigation (`8` non-READY)** | V1 `4/8` (`50%`), **V1.75 `4/8` (`50%`, `0 NO_PROGRESS`, `100%` valid evidence)**, V2 Mocked `4/8` (`50%`) | `Measured Deterministic` / `Scripted/Mocked` |
| **Tier A Document Intelligence (`N=15`)** | Deterministic `82.86%` (`100%` standard+scan PNG), Hybrid Mocked `100%`, `0%` Hallucination FAR | `Measured Deterministic` / `Scripted/Mocked` |
| **Verification Suites** | Full `pytest` `1264+` passed (`0` failed), PG16 `11/11`, Safety `25/25`, Docker Clean `3/3`, CI PASS | `Measured Deterministic` |
| **Live LLM (Tier A, Tier C, Memory A/B)** | `BLOCKED_BY_CREDENTIALS` (`ANTHROPIC_API_KEY` not yet provisioned) | `Not Yet Evaluated` |
| **Independent Holdout (`N=20`)** | `BLOCKED_BY_INDEPENDENT_REVIEW` (untouched, SHA-256 preserved) | `Not Yet Evaluated` |

## 12. Business Value & Unit Economics Basis
See [`evaluation/reports/business_metrics_handoff.md`](../../evaluation/reports/business_metrics_handoff.md) for the exact split between measured local latency (`~0.7–0.9s` deterministic E2E on Docker), unmeasured live API token costs, and commercial ROI assumptions for S5 (Trân).

## 13. Pilot Roadmap
1. **Pre-Pilot Gate:** Provision `ANTHROPIC_API_KEY` for live Tier A/C + Memory A/B benchmarks; obtain independent reviewer sign-off on 20 holdout cases; lock Controller rulings on `INT-C07`.
2. **Shadow Pilot (4–6 weeks):** Deploy with `TG_AUTH_MODE=strict`, encrypted bank account storage, and read-only ERP/email connectors in `app/integrations/` alongside AP team (shadow verification, zero payment execution).
3. **Controlled Production Rollout:** Human-in-the-loop pre-approval workflow with full audit trail.

## 14. Team Ownership
- **S1 (An):** Data Intelligence, Domain/Schemas, PO Reconstruction Skill, Evaluation & Integration Testing.
- **S2 (Hiệp):** Controlled Harness, API/Persistence/PG16, Frontend UI, Docker & CI/CD.
- **S3 (Thành):** Agent Runtime, Skill Registry, Tool Registry, Experience Memory, V1.75 Scheduler.
- **S4-Rules (Hợp):** Deterministic Verification Engines, Six-Obligation Ledger, Policy Gate, Canonical Rule Refs.
- **S5 (Trân):** Business Proposal, Unit Economics, Market Positioning & Competition Submission.

## 15. Originality & Limitations
See [`originality-disclosure.md`](originality-disclosure.md) and [`evaluation/reports/known_limitations.md`](../../evaluation/reports/known_limitations.md).
