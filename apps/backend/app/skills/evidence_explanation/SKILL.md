# SKILL-011: Evidence Explanation

- **Skill ID**: `SKILL-011`
- **Skill Name**: Evidence Explanation
- **Status**: `Scaffolded (Not Implemented)`
- **Owner**: S3 (Thành)
- **Version**: `0.1.0-draft`

## Purpose

Produce clear, evidence-grounded, human-readable explanations of verification outcomes, Policy Gate readiness decisions, and open obligations for reviewers and approvers.

## Activation Conditions

- Policy Gate produces a Payment Readiness decision (`READY`, `NEEDS_REVIEW`, `BLOCKED`).
- Human reviewer requests an evidence summary for a transaction snapshot.

## Required Inputs

- `payment_request_id` / `transaction_id`
- Policy Gate decision, obligation ledger snapshot, and structured findings

## Expected Outputs

- Concise bilingual-ready explanation strictly grounded in cited findings, documents, and policy rules.

## Allowed Tools

- Read-only transaction and evidence inspection tools (`app/tools/transactions/`).

## Evidence Requirements

- Every claim in the explanation must cite a `finding_id`, `rule_id`, or `document_id`.

## Safety Constraints

- **Cannot override or recompute Policy Gate readiness.**
- Must not hallucinate missing evidence or downplay `BLOCKED` / `CRITICAL` findings.

## Completion Criteria

- Explanation accurately reflects the Policy Gate decision and all mandatory findings for the current snapshot.

## Failure and Escalation Conditions

- Missing or inconsistent obligation snapshot → refuse to summarize as `READY` and escalate to Harness/Human.
