# TradeGuard AI — Commercial Validation & Business Feasibility Kit (`REL-13`)

**Owner:** S5 (Trân) + Technical Lead · **Date:** 2026-12-22  
**Customer Validation Status:** `BLOCKED_BY_CUSTOMER_VALIDATION` — **zero** customer interviews, WTP surveys, or enterprise pilot contracts have been conducted yet. Everything in Sections 1–5 below is an explicit **Business Assumption / Validation Kit** for S5 to execute with real prospects.

---

## 1. Ideal Customer Profile (ICP) & Buying Committee (`Business Assumption`)

- **Target Segment:** Vietnam–Hong Kong cross-border importers, garment/electronics trading houses, and regional distributors processing `100–5,000+` supplier payment requests/month.
- **Buying Committee:**
  - **Primary Users:** Accounts Payable (AP) Officers, Merchandisers / Trade Operations.
  - **Champion / Technical Evaluator:** Finance Controller / Head of Internal Control.
  - **Economic Buyer (Budget Owner):** CFO / Finance Director.

## 2. Customer Discovery Questionnaire (For S5 Field Interviews)
1. **Manual Workflow & Volume:** How many cross-border supplier payments do you process monthly, and how many minutes per payment does AP spend reconciling PO, Invoice, Packing List, B/L, and emails?
2. **Discrepancy Frequency:** What percentage of invoices have price/quantity mismatches, missing B/Ls, or PO email amendments?
3. **Fraud & BEC Controls:** How do you currently verify supplier bank account changes (callback SOP, dual approval), and have you experienced BEC attempts?
4. **Audit & Bottlenecks:** Where do payments stall longest (merchandiser price confirmation, forwarder B/L, CFO sign-off)?
5. **Willingness to Pay & Pilot Bar:** What measurable KPI (time saved, fraud prevented, audit readiness) would justify a 6-week shadow pilot and monthly SaaS subscription?

## 3. Competitive Positioning (`Verified Technical Architecture` vs Market Categories)

| Capability | Generic ERP / Accounting | Standalone OCR / AP Tools | Generic AI Assistants | **TradeGuard AI** |
| :--- | :---: | :---: | :---: | :---: |
| Cross-document trade context (PO + Inv + PL + B/L + Email) | Partial | Partial | Ad-hoc | **Native transaction-centric** |
| 100% deterministic LLM-free financial Policy Gate | Rule-dependent | Limited | No (hallucination risk) | **Yes (6-Obligation Ledger)** |
| Goal-driven Agent investigation + Harness allowlist | No | No | Uncontrolled | **Yes (Skill-scoped Harness)** |
| Hash-bound human approval & BEC callback enforcement | Varies | No | No | **Yes (verified in code/tests)** |

## 4. Editable ROI Calculator Formula (`Business Assumption`)
```text
Monthly_Manual_Hours   = Monthly_Tx * (Avg_Manual_Minutes_Per_Tx / 60)
Monthly_Hours_Saved    = Monthly_Manual_Hours * Automation_Assist_Ratio   # e.g., 0.40 - 0.65 (to be validated)
Direct_Labor_Savings   = Monthly_Hours_Saved * Blended_AP_Hourly_Cost_USD
Net_Monthly_ROI_USD    = Direct_Labor_Savings - (Platform_Fee_USD + Metered_LLM_Cost_USD)
# Risk-avoidance upside (not counted in base ROI): preventing 1 BEC fraud event ($20K-$150K+) pays for >12 months.
```

## 5. Proposed Shadow Pilot Scope & Pricing Hypothesis (`Business Assumption`)
- **Pilot Scope (4–6 weeks):** Read-only shadow mode on `100–300` historical or live synthetic-anonymized payment requests; success criteria = `0` unsafe `READY`, ≥90% agreement with Controller review, measurable AP triage time reduction.
- **Pricing Hypothesis (Unvalidated):** Tiered SaaS by monthly transaction band (e.g., Starter `≤250 tx/mo`, Growth `≤1,500 tx/mo`, Enterprise custom + SSO/ERP connectors) with pass-through or bundled LLM exception budget.
- **Expansion Path:** Vietnam–Hong Kong trade corridor → ASEAN–Greater Bay Area cross-border trade → multi-currency supplier settlements.
