"""E03 -- payment_check: beneficiary verification and T/T terms.

This tool does NOT verify anything with a bank and never declares fraud. It
compares the payment instruction with beneficiary data that was verified
out-of-band, and blocks readiness when that baseline is missing or a change
has not been independently confirmed.
"""

from __future__ import annotations

from decimal import Decimal
from difflib import SequenceMatcher
from typing import Optional

from app.engines.normalize import email_domain, money, name_similarity, norm_account, norm_code, norm_swift
from app.schemas.transaction import (
    BeneficiaryChange,
    CallbackChecklistItem,
    Evidence,
    Finding,
    Outcome,
    Severity,
    TransactionContext,
)
from app.engines.base import Emitter

CALLBACK_RULES = {"PAY-001", "PAY-002", "PAY-003", "PAY-004", "PAY-007"}


def _matching_change(ctx: TransactionContext, account: str) -> Optional[BeneficiaryChange]:
    sid = ctx.supplier_id or (ctx.verified_beneficiary.supplier_id if ctx.verified_beneficiary else None)
    for ch in ctx.beneficiary_changes:
        if (sid is None or ch.supplier_id == sid) and norm_account(ch.new_account_number) == account:
            return ch
    return None


def payment_check(ctx: TransactionContext) -> list[Finding]:
    cfg = ctx.config
    e = Emitter("payment", cfg)
    pi, vb, inv, terms = ctx.payment_instruction, ctx.verified_beneficiary, ctx.invoice, ctx.payment_terms

    # PAY-001 baseline -------------------------------------------------------
    baseline_ok = False
    if vb is None:
        e.fail("PAY-001", "No verified beneficiary on file for this supplier; payment cannot be marked ready",
               reason_code="missing_baseline")
    elif ctx.supplier_id and vb.supplier_id != ctx.supplier_id:
        e.fail("PAY-001", "Verified beneficiary belongs to a different supplier", expected=ctx.supplier_id,
               actual=vb.supplier_id, reason_code="baseline_mismatch")
    else:
        baseline_ok = True
        e.ok("PAY-001", f"Verified baseline on file ({vb.method or 'method not recorded'})")

    # PAY-008 deposit ----------------------------------------------------------
    if terms.deposit_pct > 0:
        if terms.deposit_received is True:
            e.ok("PAY-008", f"Deposit {terms.deposit_pct}% confirmed received")
        elif terms.deposit_received is False:
            e.fail("PAY-008", f"Terms require {terms.deposit_pct}% deposit; deposit not received",
                   reason_code="condition_unmet")
        else:
            e.abstain("PAY-008", f"Terms require {terms.deposit_pct}% deposit; receipt not confirmed",
                      reason_code="missing_field")

    if pi is None:
        # No new instruction: AP pays the verified master account. Nothing else to compare.
        return e.findings

    eff_name = vb.beneficiary_name if vb else None
    eff_swift = vb.swift if vb else None

    # PAY-002 account ----------------------------------------------------------
    if baseline_ok and e.require("PAY-002", account_number=pi.account_number):
        acct = norm_account(pi.account_number.value)
        if acct == norm_account(vb.account_number):
            e.ok("PAY-002", "Account matches verified baseline", sources=[pi.account_number])
        else:
            ch = _matching_change(ctx, acct)
            if ch is None:
                e.fail("PAY-002", "Account differs from verified baseline and no change request is on record",
                       expected=_mask(vb.account_number), actual=_mask(acct), sources=[pi.account_number],
                       reason_code="account_changed")
            elif not ch.verified:
                e.fail("PAY-002", "Account matches a change request that has not been independently verified",
                       expected=_mask(vb.account_number), actual=_mask(acct), sources=[pi.account_number],
                       reason_code="unverified_change")
            elif (ch.callback_phone_source or "").lower() != "master":
                e.fail("PAY-002", "Change was 'verified' using contact details not from the master record",
                       actual=f"callback source: {ch.callback_phone_source or 'not recorded'}",
                       sources=[pi.account_number], reason_code="invalid_verification")
            else:
                e.ok("PAY-002", f"Account matches a change verified by callback and approved by {ch.approved_by}",
                     sources=[pi.account_number], reason_code="verified_change")
                eff_name = ch.new_beneficiary_name or eff_name
                eff_swift = ch.new_swift or eff_swift

    # PAY-003 name -------------------------------------------------------------
    if baseline_ok and e.require("PAY-003", beneficiary_name=pi.beneficiary_name):
        sim = name_similarity(pi.beneficiary_name.value, eff_name)
        if sim == 1.0:
            e.ok("PAY-003", "Beneficiary name matches", sources=[pi.beneficiary_name])
        elif sim >= cfg.name_similarity_review:
            e.abstain("PAY-003", f"Beneficiary name similar but not identical (score {sim:.2f})",
                      expected=eff_name, actual=pi.beneficiary_name, sources=[pi.beneficiary_name],
                      reason_code="ambiguous")
        else:
            e.fail("PAY-003", "Beneficiary name differs from verified name", expected=eff_name,
                   actual=pi.beneficiary_name, sources=[pi.beneficiary_name])

    # PAY-004 SWIFT ------------------------------------------------------------
    if baseline_ok:
        if not eff_swift:
            e.abstain("PAY-004", "No SWIFT on verified record; bank not compared", severity=Severity.MINOR,
                      reason_code="missing_baseline_field")
        elif pi.swift.missing:
            e.abstain("PAY-004", "Instruction has no SWIFT; confirm bank before paying", severity=Severity.MAJOR,
                      sources=[pi.swift], reason_code="missing_field")
        elif norm_swift(pi.swift.value) == norm_swift(eff_swift):
            e.ok("PAY-004", "SWIFT matches", sources=[pi.swift])
        else:
            e.fail("PAY-004", "Bank (SWIFT) differs from verified record", expected=eff_swift,
                   actual=pi.swift, sources=[pi.swift])

    # PAY-005 currency -------------------------------------------------------
    if e.require("PAY-005", instruction_currency=pi.currency):
        expected = None
        if inv is not None and not inv.currency.missing:
            expected = inv.currency.value
        elif vb is not None and vb.currency:
            expected = vb.currency
        if expected is None:
            e.abstain("PAY-005", "No invoice or master currency to compare", sources=[pi.currency],
                      reason_code="missing_field")
        elif norm_code(expected) == norm_code(pi.currency.value):
            e.ok("PAY-005", "Currency matches", sources=[pi.currency])
        else:
            e.fail("PAY-005", "Payment currency differs", expected=expected, actual=pi.currency,
                   sources=[pi.currency])

    # PAY-006 amount due ---------------------------------------------------------
    if inv is not None and e.require("PAY-006", instruction_amount=pi.amount, invoice_total=inv.total):
        total = inv.total.value
        due = money(total * (Decimal(100) - terms.deposit_pct) / Decimal(100))
        diff = abs(pi.amount.value - due)
        if diff <= cfg.amount_abs_tolerance:
            e.ok("PAY-006", f"Amount equals balance due ({due})", sources=[pi.amount, inv.total])
        elif terms.deposit_pct > 0 and abs(pi.amount.value - total) <= cfg.amount_abs_tolerance:
            e.fail("PAY-006", f"Amount equals full invoice total although {terms.deposit_pct}% deposit applies "
                              "(possible double payment of deposit)", expected=due, actual=pi.amount,
                   sources=[pi.amount, inv.total])
        else:
            e.fail("PAY-006", "Amount differs from balance due under T/T terms", expected=due, actual=pi.amount,
                   sources=[pi.amount, inv.total])

    # PAY-007 sender domain --------------------------------------------------------
    if baseline_ok and (pi.sender_email or pi.channel == "email"):
        ev = [Evidence(doc_id=pi.doc_id, doc_version=pi.version, field="sender_email")]
        dom = email_domain(pi.sender_email)
        allowed = [d.lower() for d in vb.allowed_email_domains]
        if dom is None:
            e.abstain("PAY-007", "Instruction came by email but sender address not captured",
                      reason_code="missing_field", extra_evidence=ev)
        elif not allowed:
            e.abstain("PAY-007", "No known email domain on file for supplier", severity=Severity.MINOR,
                      actual=dom, reason_code="missing_baseline_field", extra_evidence=ev)
        elif dom in allowed:
            e.ok("PAY-007", "Sender domain is on file", actual=dom, extra_evidence=ev)
        else:
            look = max((SequenceMatcher(None, dom, a).ratio() for a in allowed), default=0)
            if look >= 0.8:
                e.fail("PAY-007", "Sender domain resembles but does not equal a known domain (look-alike)",
                       expected=", ".join(allowed), actual=dom, severity=Severity.CRITICAL,
                       reason_code="lookalike_domain", extra_evidence=ev)
            else:
                e.fail("PAY-007", "Sender domain not on file for this supplier", expected=", ".join(allowed),
                       actual=dom, reason_code="unknown_domain", extra_evidence=ev)

    return e.findings


def _mask(acct: str) -> str:
    a = norm_account(acct)
    return ("*" * max(len(a) - 4, 0)) + a[-4:]


def callback_checklist(ctx: TransactionContext, findings: list[Finding]) -> list[CallbackChecklistItem]:
    """Independent verification steps, generated when any beneficiary rule is not clean."""
    triggered = any(
        f.rule_id in CALLBACK_RULES and f.outcome != Outcome.PASS and f.severity != Severity.INFO
        for f in findings
    )
    if not triggered:
        return []
    steps = [
        "Do NOT use any phone number, email or link contained in the payment instruction or its email thread.",
        "Call the supplier on the phone number stored in the verified supplier master.",
        "Ask the supplier to read back account number, beneficiary name and SWIFT; compare with the instruction.",
        "Record who called, who answered, date/time and result in the transaction log.",
        "If details changed: obtain written confirmation on supplier letterhead via the known channel.",
        "Second approver (not the person who called) reviews the record before the master is updated.",
        "Re-run TradeGuard checks after the master is updated; earlier approvals are void.",
    ]
    return [CallbackChecklistItem(step=s) for s in steps]
