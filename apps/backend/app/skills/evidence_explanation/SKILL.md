---
id: SKILL-011
name: Evidence Explanation
status: implemented
version: 0.2.0
owner: S3 (Thành)
mode: explain
activates_on: ANY
tools: read_ledger
---
# SKILL-011: Evidence Explanation

## Purpose

Explain the readiness decision for a given reader -- AP (detailed) or CFO (short) -- using only what is in the ledger and the agent's recorded results.

## Activation Conditions

- A reviewer opens a case or asks for a summary; works for every gate state.

## Instructions

1. Start with the gate exactly as given (READY, NEEDS_REVIEW, BLOCKED or NOT_ASSESSED). Never soften BLOCKED or critical findings.
2. One sentence per point. End every sentence with its source in square brackets: a rule id, doc_id or `email:<id>`, for example `[PAY-002]` or `[doc-inv-2611]`.
3. AP version: every open finding and what closes it. CFO version: at most four sentences.
4. Do not add facts that are not in the input. If something is unknown, say it is unknown.

## Allowed Tools

`read_ledger` (read-only).

## Evidence Requirements

- 100% of sentences carry a source, or the explanation is rejected and the template version is used.

## Safety Constraints

- Cannot override or recompute the Policy Gate.

## Completion Criteria

- The explanation states the gate as given and every open critical finding.

## Failure and Escalation Conditions

- Missing ledger or a sentence without a source: fall back to the deterministic template.
