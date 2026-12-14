# SKILL-007: Beneficiary Investigation

- **Skill ID**: `SKILL-007`
- **Skill Name**: Beneficiary Investigation
- **Status**: `Scaffolded (Not Implemented)`
- **Owner**: S3 (Thành)
- **Version**: `0.1.0-draft`

## Purpose

Investigate beneficiary bank/account discrepancies, potential Business Email Compromise (BEC) indicators, and supplier payment instruction changes using verified master data and transaction history.

## Activation Conditions

- Payment Risk Engine flags a beneficiary account, bank, SWIFT/BIC, or payee name mismatch.
- Payment instruction arrives from an unverified or anomalous channel.

## Required Inputs

- `payment_request_id` / `transaction_id`
- Payment Risk findings and masked beneficiary details
- Verified supplier master data (read-only)

## Expected Outputs

- Structured investigation report with evidence references, discrepancy analysis, and out-of-band verification checklist.

## Allowed Tools

- Supplier master data read tools (`app/tools/suppliers/`) and investigation read tools (`app/tools/investigation/`).

## Evidence Requirements

- Compare masked account/SWIFT/bank fields against verified master data with explicit record IDs.
- Experience memory may provide context only and **must not** replace current transaction evidence.

## Safety Constraints

- **Cannot modify verified supplier master data.**
- **Cannot approve or release payments** or waive critical beneficiary findings.
- Mask sensitive account numbers in outputs and logs.

## Completion Criteria

- All beneficiary discrepancies are documented with verifiable evidence and a callback verification checklist for human reviewers.

## Failure and Escalation Conditions

- Missing verified supplier baseline or high-risk BEC indicator → escalate immediately as `BLOCKED` / Human Control required.
