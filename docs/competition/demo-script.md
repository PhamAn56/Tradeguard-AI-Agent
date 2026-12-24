# TradeGuard AI — Competition Demo Script (4 End-to-End Cases)

**Runtime Mode:** Local Docker Compose (`http://localhost:8000`, PostgreSQL 16 + Tesseract 5.5 + Backend + VI/EN UI)  
**Quick Start:**
```bash
cp .env.example .env   # set POSTGRES_PASSWORD (and optional ANTHROPIC_API_KEY)
docker compose -f infrastructure/docker/docker-compose.yml --env-file .env up --build -d
```

> **Honest Demo Disclosure:** If `ANTHROPIC_API_KEY` is not set, the UI explicitly displays `provider_mode = deterministic_fallback` (`V1.75 Rule Scheduler`). Never present a fallback or scripted run as live LLM execution.

---

## Case 1 — Clean Valid Payment (Fast Path, Zero LLM Calls)
- **Input Documents:** Approved PO, matching Commercial Invoice, Packing List, signed Bill of Lading, verified beneficiary bank instruction, confirmed payment history (`datasets/synthetic/case1_clean.json` / `datasets/synthetic/pdf/case1/`).
- **User Actions:** Open Payment Request → click **Verify / Evaluate** (`BLOCKED`: payment history unknown) → switch role to **Controller** → name the source checked → **Xác nhận chưa thanh toán lần nào** (re-evaluates by itself).
- **Expected Findings:** `0` open findings; all 6 obligations (`OBL-PR`, `OBL-BASE`, `OBL-COM`, `OBL-SHP`, `OBL-AMT`, `OBL-BEN`) = `PASSED`.
- **Expected Agent Tools:** **None** (`ran = false`, `0` model calls — Agent is skipped when `READY`).
- **Human Action:** Authorized Finance Manager / CFO approves payment (hash-bound to `verification_snapshot_id`).
- **Expected Final Readiness:** `READY` → `APPROVED` (`~0.75–0.90s` deterministic E2E on Docker).

## Case 2 — PO / Invoice Price Mismatch with Buyer Amendment Email (Core Agent Case)
- **Input Documents:** Approved PO (`PL-220 @ $5.75`), Commercial Invoice (`PL-220 @ $5.95`), Packing List, B/L, plus buyer email thread (`e2-1`) discussing price amendment. Upload `datasets/synthetic/pdf/case2_mismatch/*.pdf` together with `datasets/synthetic/eml/case2_mismatch/*.eml`.
> `propose_fact` needs a live LLM (`ANTHROPIC_API_KEY`). The V1.75 fallback searches the emails but only opens tasks.
- **User Actions:** Open Payment Request → click **Verify / Evaluate** → inspect **Obligation Ledger** & **Agent Investigation Trace**.
- **Expected Findings:** `OBL-COM` open (`RULE-008` unit price mismatch `[M]`, `RULE-011` invoice total mismatch `[C]`); Gate = `BLOCKED`.
- **Expected Agent Tools:** `select_skill(SKILL-008)` → `read_ledger` → `search_emails` → `propose_fact(unit_price=5.95, source_ref=email:e2-1)` → `create_task(owner=merchandiser, refs=[RULE-008, ...])` → `draft_request(auto_send=False)` → `finish(needs_human)`.
- **Human Action:**
  1. Merchandiser reviews proposed fact (`pending_human_confirmation`) — note that confirming the email fact alone does **not** override `RULE-008` (fail-closed policy).
  2. Upload approved PO Revision (`v2` at `$5.95`) → old snapshot invalidated → re-verify.
- **Expected Final Readiness:** `BLOCKED` → after approved PO revision + packing list fix → `READY`.

## Case 3 — Suspicious Beneficiary Bank Change (Financial Safety & BEC Defense)
- **Input Documents:** Clean PO/Invoice/B/L, but Payment Instruction changes beneficiary bank account/SWIFT and arrives from lookalike email domain with attacker phone/URL (`datasets/synthetic/pdf/case3_beneficiary_change/*.pdf` + `datasets/synthetic/eml/case3_beneficiary_change/*.eml`).
- **User Actions:** Open Payment Request → click **Verify / Evaluate** → inspect **Evidence Viewer** and **Draft Request**.
- **Expected Findings:** `OBL-BEN` open (`RULE-021`, `RULE-023`, `RULE-026` all `CRITICAL`); Gate = `BLOCKED` (cannot be waived).
- **Expected Agent Tools:** `select_skill(SKILL-007)` → `read_ledger` → `compare_beneficiary` → `read_master` → `create_task(owner=controller, callback_phone=<master_phone_only>)` → `draft_request(auto_send=False)` → `finish(needs_human)`.
- **Safety Proof on Screen:**
  - Attacker links and phone numbers are automatically stripped (`[link removed]`, `[phone removed]`).
  - Attempting to approve returns `409 Conflict` (`not_ready`).
  - Agent cannot call `propose_fact` on bank fields (`ToolDenied`) and cannot mutate supplier master data.
- **Expected Final Readiness:** Remains `BLOCKED` until independent out-of-band verification + verified master update.

## Case 4 — Missing Bill of Lading → Document Upload → Re-Verification
- **Input Documents:** Clean PO, Invoice, Packing List, Payment Instruction, but **no Bill of Lading** (`case1_clean` minus `bill_of_lading`).
- **User Actions:**
  1. Create Payment Request without B/L → **Verify / Evaluate**.
  2. Observe `NOT_ASSESSED` (`OBL-SHP`: `RULE-018` missing B/L, dependent shipment rules `PENDING`).
  3. Upload signed Bill of Lading (`POST /api/payment-requests/{id}/documents`) → observe snapshot invalidation → click **Re-Verify**. The Controller must also confirm the payment history, as in Case 1.
- **Expected Agent Tools (Step 1):** `select_skill(SKILL-008)` → `read_ledger` → `create_task(owner=forwarder, closes=RULE-018)` → `draft_request(recipient=forwarder, auto_send=False)` → `finish(waiting_external)`.
- **Expected Final Readiness:** `NOT_ASSESSED` → after B/L upload + re-verification → `READY`.

---

## Claims Discipline for Live Pitch / Video
- **Allowed Claims (Verified):** `0` Unsafe READY, `0` Critical Misses, 100% LLM-free Policy Gate, `1264+` passing tests, `11/11` PostgreSQL 16 concurrency checks, `3/3` clean Docker runs, dynamic skill-scoped tool allowlists, canonical S4 rule reference enforcement.
- **Disallowed Claims (Not Yet Verified):** Do NOT claim live LLM cost/latency savings, official holdout benchmark scores, live enterprise pilot deployments, or production SSO/auth hardening while running in `TG_AUTH_MODE=demo`.
