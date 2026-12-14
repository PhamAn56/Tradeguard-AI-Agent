# SKILL-003: PO Reconstruction

- **Skill ID**: `SKILL-003`
- **Skill Name**: PO Reconstruction
- **Status**: `Scaffolded (Not Implemented)`
- **Owner**: S1 (Hợp)
- **Version**: `0.1.0-draft`

## Purpose

Reconstruct the effective Purchase Order state across base POs, amendments, and approval registers to assemble a trusted comparison baseline for commercial verification.

## Activation Conditions

- Multiple PO revisions or amendment notices exist for a transaction.
- Commercial Invoice references a PO revision requiring reconciliation against the approval register.

## Required Inputs

- `transaction_id`
- Extracted PO documents and amendment references
- Trusted PO approval register records (read-only)

## Expected Outputs

- Reconstructed PO summary (line items, quantities, unit prices, total amount, revision status) with explicit trust boundary tags.

## Allowed Tools

- Document and transaction read tools (`app/tools/documents/`, `app/tools/transactions/`).

## Evidence Requirements

- Cite exact PO number, revision ID, and approval register match for every reconstructed term.

## Safety Constraints

- **Cannot approve PO revisions.** Unapproved PO revisions must remain untrusted.
- Cannot alter verified approval registers.

## Completion Criteria

- Effective PO baseline is reconstructed and clearly marked as `approved` or `unapproved_pending_human`.

## Failure and Escalation Conditions

- Conflicting PO revisions or missing approval register entry → escalate to Human Control.
