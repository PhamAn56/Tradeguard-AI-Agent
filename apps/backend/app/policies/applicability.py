"""Applicability of catalog rules to one transaction (BRD v1.3 section 9).

Policy decides which rules apply, never the Agent and never the check tool.
A rule applies when every condition in ``RuleSpec.applies_when`` holds; a
rule with no condition is mandatory. Conditions are evaluated on server-side
context only (the client cannot send master/config once S1-02 fixes BUG-01/03).

``expected_subjects`` lists, per line-level rule, every subject that must
report a result before the rule counts as complete (BRD 9: OBL-COM is complete
only when every line and the total have been checked).
"""

from __future__ import annotations

from app.engines import subjects
from app.policies import catalog
from app.policies.catalog import Condition, RuleKind
from app.schemas.transaction import DocType, TransactionContext

EMAIL = "email"


def instruction_channel(ctx: TransactionContext) -> str | None:
    pi = ctx.payment_instruction
    if pi is None or pi.channel is None or not pi.channel.strip():
        return None
    return pi.channel.strip().lower()


def condition_holds(ctx: TransactionContext, cond: Condition) -> bool:
    pi = ctx.payment_instruction
    if cond == Condition.PAYMENT_INSTRUCTION:
        return pi is not None
    if cond == Condition.INSTRUCTION_BY_EMAIL:
        if pi is None:
            return False
        channel = instruction_channel(ctx)
        if channel is not None:
            return channel == EMAIL  # a recorded channel decides
        # Channel unknown: email cannot be ruled out, so the sender-domain rule applies
        # (fail-closed). Without a sender address the rule stays PENDING -> never READY.
        return True
    if cond == Condition.DEPOSIT_REQUIRED:
        return ctx.payment_terms.deposit_pct > 0
    if cond == Condition.FINAL_BL_REQUIRED:
        # No explicit "final B/L" flag in the policy profile yet: fail-closed, require a
        # final B/L whenever the B/L is a required document.
        # TODO(S1/S2 Policy Profile): replace with an explicit final_bl_required flag.
        return DocType.BILL_OF_LADING in ctx.config.required_documents
    raise ValueError(f"unknown applicability condition: {cond}")


def applicable_rules(ctx: TransactionContext) -> dict[str, bool]:
    """Every check rule id -> whether it applies to this transaction."""
    return {
        r.rule_id: all(condition_holds(ctx, c) for c in r.applies_when)
        for r in catalog.all_rules()
        if r.kind == RuleKind.CHECK
    }


def expected_subjects(ctx: TransactionContext) -> dict[str, list[str]]:
    """Line-level rule id -> subjects that must each report a result.

    Rules not listed are evaluated once per transaction (any result completes them).
    When the documents are missing the list is empty; the rule then stays PENDING
    until it reports anything, and the missing document is reported by RULE-018.
    """
    inv, po, pl = ctx.invoice, ctx.po, ctx.packing_list
    inv_lines = [subjects.invoice_line(i, l) for i, l in enumerate(inv.lines, start=1)] if inv else []
    po_lines = ([subjects.po_line(k, l) for k, l in {subjects.line_key(l): l for l in po.lines}.items()]
                if po else [])
    pl_lines = [subjects.packing_line(i, l) for i, l in enumerate(pl.lines, start=1)] if pl else []
    out = {
        "RULE-005": inv_lines,  # DOC-020 line matched to PO
        "RULE-007": inv_lines,  # DOC-022 unit
        "RULE-008": inv_lines,  # DOC-023 price
        "RULE-009": inv_lines,  # DOC-024 line arithmetic
        "RULE-006": po_lines,   # DOC-021 qty per PO line
        "RULE-017": pl_lines,   # SHP-006 PL qty per item
        "RULE-018": [dt.value for dt in subjects.required_documents(ctx.config)],  # SHP-010
    }
    return {rid: subs for rid, subs in out.items() if subs}
