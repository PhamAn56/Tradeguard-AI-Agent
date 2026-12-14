# SKILL-008: Exception Resolution

- **Skill ID**: `SKILL-008`
- **Skill Name**: Exception Resolution
- **Status**: `Scaffolded (Not Implemented)`
- **Owner**: S3 (Thành)
- **Version**: `0.1.0-draft`

## Purpose

Generate structured resolution tasks and draft follow-up communications (e.g., supplier clarification emails, document revision requests) for open verification findings.

## Activation Conditions

- One or more verification obligations or findings are in `OPEN` / `NEEDS_REVIEW` / `BLOCKED` status.

## Required Inputs

- `payment_request_id` / `transaction_id`
- Structured `RiskFinding` / obligation list and evidence references

## Expected Outputs

- Actionable `ResolutionTask` objects and draft messages for human review (copy/edit/send by human only).

## Allowed Tools

- Resolution drafting tools (`app/tools/resolution/`).

## Evidence Requirements

- Every resolution task and draft message must link directly to specific `finding_id` and `evidence_reference` values.

## Safety Constraints

- **Cannot automatically send external messages or emails.**
- **Cannot waive exceptions or alter policy outcomes.**

## Completion Criteria

- Every open finding has a corresponding structured resolution task and/or human-reviewable draft.

## Failure and Escalation Conditions

- Contradictory findings or missing evidence references → flag for manual trade finance officer handling.
