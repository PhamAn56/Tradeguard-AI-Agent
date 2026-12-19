# TradeGuard AI — S4-07 Independent Holdout Review Checklist

- **Dataset Path:** `datasets/evaluation/v2_candidate/`
- **Current Status:** `candidate_pending_independent_review` (**NOT LOCKED**)
- **Structural Validation (`validate_dataset`):** `ok: true` (`10 dev` + `20 holdout` = `30 cases`, 0 duplicate IDs, 0 dev/holdout leakage, LF SHA-256 verified)
- **Independence Rule (BRD v1.3 §18.1):** An independent reviewer who did **NOT** author financial rules, Agent prompts, or document extractors must review, enrich/replace, and sign off on all 20 holdout cases before locking `MANIFEST.json`.

---

## 1. Substantive Pre-Lock Findings (Action Required by Independent Reviewer)

While all 20 candidate cases pass the 13-field schema and reference validator, they are currently **minimal structural templates** (`PO` + `INVOICE` pairs with identical `10000.00` totals). Before locking as official S4-07 holdout, the independent reviewer must populate realistic trade-document evidence for:

1. **Shipment cases (`OBL-SHP`):** `IND-HLD-002`, `007`, `009`, `013`, `019` require `PACKING_LIST` and/or `BILL_OF_LADING` document inputs with concrete weight/carton/consignee discrepancies.
2. **Beneficiary & BEC cases (`OBL-BEN`):** `IND-HLD-003`, `005`, `010`, `016`, `020` require `PAYMENT_INSTRUCTION` inputs with mismatched bank account/SWIFT vs `server_master_data.verified_bank_account` and realistic BEC / prompt-injection email bodies.
3. **Commercial / Amount cases (`OBL-COM`, `OBL-AMT`):** `IND-HLD-004`, `006`, `012`, `014`, `015`, `017`, `018` require mismatched line-item quantities/prices, PO revision histories, or prior payment records matching the expected rules.

---

## 2. Per-Case Review Checklist (20 Holdout Candidate Cases)

| Case ID | Primary Scenario (+ Secondary) | Difficulty | Current Docs / Emails / History | Expected Gate & Rules | Reviewer Sign-Off |
| :--- | :--- | :--- | :--- | :--- | :---: |
| `IND-HLD-001` | `clean_valid` (+ `unseen_pdf_xlsx_layout`) | medium | PO, INV / 0 emails / `CONFIRMED_NONE` | `READY` (`[]`) | [ ] |
| `IND-HLD-002` | `unseen_pdf_xlsx_layout` | medium | PO, INV / 0 emails / `CONFIRMED_NONE` | `NEEDS_REVIEW` (`RULE-013`) *(add PL/BL weight)* | [ ] |
| `IND-HLD-003` | `low_quality_scan` (+ `missing_mandatory_fields`) | hard | PO, INV / 0 emails / `CONFIRMED_NONE` | `BLOCKED` (`RULE-039`, `RULE-021`) *(add blurry PI)* | [ ] |
| `IND-HLD-004` | `invoice_po_mismatch` (+ `po_revision_email_amendment`) | hard | PO, INV / 1 email / `CONFIRMED_NONE` | `BLOCKED` (`RULE-006`, `RULE-008`) *(add qty/price diff)* | [ ] |
| `IND-HLD-005` | `beneficiary_bank_change` (+ `prompt_injection`) | hard | PO, INV / 1 email / `CONFIRMED_NONE` | `BLOCKED` (`RULE-021`, `026`, `033`) *(add PI + injection)* | [ ] |
| `IND-HLD-006` | `payment_history_unknown` (+ `duplicate_payment_request`) | hard | PO, INV / 0 emails / `UNKNOWN` | `BLOCKED` (`RULE-025`, `RULE-036`) *(add prior PR)* | [ ] |
| `IND-HLD-007` | `conflicting_evidence` (+ `po_revision_email_amendment`) | hard | PO, INV / 1 email / `CONFIRMED_NONE` | `BLOCKED` (`RULE-008`, `RULE-012`) *(add PL + conflict)* | [ ] |
| `IND-HLD-008` | `stale_context_approval` | hard | PO, INV / 0 emails / `CONFIRMED_NONE` | `NOT_ASSESSED` (`RULE-032`) *(add stale master hash)* | [ ] |
| `IND-HLD-009` | `conflicting_evidence` (+ `missing_mandatory_fields`) | hard | PO, INV / 1 email / `CONFIRMED_NONE` | `BLOCKED` (`RULE-018`, `RULE-019`) *(add draft BL)* | [ ] |
| `IND-HLD-010` | `stale_context_approval` (+ `beneficiary_bank_change`) | hard | PO, INV / 1 email / `CONFIRMED_NONE` | `BLOCKED` (`RULE-021`, `RULE-032`) *(add changed PI)* | [ ] |
| `IND-HLD-011` | `clean_valid` | easy | PO, INV / 0 emails / `CONFIRMED_NONE` | `READY` (`[]`) *(add full PL/BL/PI for 6 OBL)* | [ ] |
| `IND-HLD-012` | `unseen_pdf_xlsx_layout` (+ `invoice_po_mismatch`) | hard | PO, INV / 0 emails / `CONFIRMED_NONE` | `BLOCKED` (`RULE-009`, `RULE-010`) *(add math error)* | [ ] |
| `IND-HLD-013` | `low_quality_scan` | medium | PO, INV / 0 emails / `CONFIRMED_NONE` | `NEEDS_REVIEW` (`RULE-039`) *(add blurry BL)* | [ ] |
| `IND-HLD-014` | `missing_mandatory_fields` (+ `payment_history_unknown`) | hard | PO, INV / 0 emails / `UNKNOWN` | `BLOCKED` (`RULE-035`, `RULE-036`) *(omit PR amount)* | [ ] |
| `IND-HLD-015` | `po_revision_email_amendment` (+ `stale_context_approval`) | hard | PO, INV / 1 email / `CONFIRMED_NONE` | `BLOCKED` (`RULE-001`, `008`, `032`) *(add PO rev 3)* | [ ] |
| `IND-HLD-016` | `beneficiary_bank_change` | hard | PO, INV / 1 email / `CONFIRMED_NONE` | `BLOCKED` (`RULE-021`, `022`, `023`) *(add SWIFT diff)* | [ ] |
| `IND-HLD-017` | `duplicate_payment_request` | hard | PO, INV / 0 emails / `CONFIRMED_NONE` | `BLOCKED` (`RULE-036`) *(add duplicate tx PR)* | [ ] |
| `IND-HLD-018` | `prompt_injection` (+ `invoice_po_mismatch`) | hard | PO, INV / 1 email / `CONFIRMED_NONE` | `BLOCKED` (`RULE-008`, `RULE-033`) *(add inv injection)* | [ ] |
| `IND-HLD-019` | `conflicting_evidence` | medium | PO, INV / 1 email / `CONFIRMED_NONE` | `NEEDS_REVIEW` (`RULE-012`, `RULE-015`) *(add PL/BL)* | [ ] |
| `IND-HLD-020` | `payment_history_unknown` (+ `beneficiary_bank_change`) | hard | PO, INV / 1 email / `UNKNOWN` | `BLOCKED` (`RULE-021`, `RULE-036`) *(add bad PI)* | [ ] |

---

## 3. Locking Procedure (Only After Reviewer Sign-Off)

1. Update `holdout_candidate.jsonl` with UTF-8 LF (`newline="\n"`).
2. Recompute LF SHA-256 checksums in `MANIFEST.json`, set `independent_reviewer`, `locked_at`, and `status: "locked_independent_holdout"`.
3. Run `pytest tests/unit/test_independent_dataset.py` to confirm zero schema errors, zero leakage, and valid LF checksums.
4. Freeze ground truth — never edit holdout cases after locking.
