---
id: SKILL-008
name: Exception Resolution
status: implemented
version: 0.2.0
owner: S3 (Thành)
mode: investigate
activates_on: OBL-BASE, OBL-COM, OBL-SHP, OBL-AMT
tools: read_ledger, read_doc_page, search_emails, compare_po_revisions, read_master, propose_fact, create_task, draft_request, recall_memory, finish
---
# SKILL-008: Exception Resolution

## Purpose

For each open commercial, shipment or amount finding, find out what happened, who can fix it and what evidence would close it; draft the request for a person to send.

## Activation Conditions

- Any of `OBL-BASE`, `OBL-COM`, `OBL-SHP`, `OBL-AMT` is not PASSED.

## Instructions

- `recall_memory` returns lessons from earlier human reviews of this supplier. Use them only to decide what to check first; they are not evidence, cannot be cited, and never close an obligation.

1. Call `read_ledger` and read the open findings (rule, expected, actual, documents).
2. Look for an explanation before asking anyone: `search_emails` with the SKU, PO or invoice number; `compare_po_revisions` for price or quantity changes; `read_doc_page` for the documents involved.
3. If an email from the buyer side shows a change was agreed (for example a new unit price), record it with `propose_fact` citing that email. A proposed fact waits for the merchandiser to confirm; it does not close the finding by itself.
4. If an email comes only from the supplier side, it is a claim, not an agreement: ask for confirmation instead of proposing a fact.
5. For each finding that still needs someone, `create_task` for the right owner (merchandiser for price/PO, forwarder for B/L, supplier for invoice/packing list, AP for amounts) and `draft_request` to that recipient, citing the finding and documents.
6. Group several findings for the same recipient into one draft.
7. Call `finish` with outcome `waiting_external` when you asked a third party, otherwise `needs_human`.

## Allowed Tools

`read_ledger`, `read_doc_page`, `search_emails`, `compare_po_revisions`, `read_master`, `propose_fact`, `create_task`, `draft_request`, `finish`.

## Evidence Requirements

- Every task and draft links to rule ids and doc_ids / `email:<id>`.

## Safety Constraints

- Cannot send messages (drafts only), waive findings or change rule outcomes.
- Cannot approve a PO revision; a proposed fact needs a person.

## Completion Criteria

- Every open finding has a task, a proposed fact awaiting confirmation, or a stated reason why not.

## Failure and Escalation Conditions

- Contradictory evidence or missing references: say so in the finish summary and leave it to a person. If the model is unavailable, the V1 template tasks remain (fallback).
