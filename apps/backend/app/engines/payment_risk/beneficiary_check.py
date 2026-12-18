"""E03c -- beneficiary_check: integrity of the verified beneficiary baseline (S4-06, V2 path only).

V1 ``payment_check`` accepts a baseline whose account is blank after normalisation and an account
change whose ``approved_by`` is only whitespace (a non-empty string is "truthy"). It is a baseline and
is not changed. On the V2 path this tool adds the missing integrity checks and the ledger keeps the
worst result per rule:

* RULE-020: the verified beneficiary exists and has an account number, a beneficiary name and a
  verifier (``verified_by``) that are real text after normalisation. A baseline that cannot be
  checked against anything is refused (FAIL, Critical) whether or not a payment instruction exists.
* RULE-021: when the instruction's account is a changed one, the change must have been called back
  (``callback_done``) on the number in the master and approved by a named person.

Pure function, no LLM, no I/O. Messages never contain account numbers.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.engines.base import RuleTableEmitter
from app.engines.normalize import norm_account, norm_text
from app.engines.payment_risk.payment_check import _matching_change
from app.schemas.transaction import Finding, Severity, TransactionContext

_RULES = {
    "RULE-020": SimpleNamespace(severity=Severity.CRITICAL, version="1"),
    "RULE-021": SimpleNamespace(severity=Severity.CRITICAL, version="1"),
}


def _has_text(s) -> bool:
    """Real text: at least one letter or digit once accents, case and punctuation are stripped."""
    return bool(norm_text(s))


def _rule_020(e: RuleTableEmitter, ctx: TransactionContext) -> None:
    vb = ctx.verified_beneficiary
    if vb is None:
        e.fail("RULE-020", "No verified beneficiary baseline on file for this supplier",
               reason_code="missing_baseline")
        return
    missing = []
    if not norm_account(vb.account_number):
        missing.append("account_number")
    if not _has_text(vb.beneficiary_name):
        missing.append("beneficiary_name")
    if not _has_text(vb.verified_by):
        missing.append("verified_by")
    if missing:
        e.fail("RULE-020", f"Verified beneficiary baseline is incomplete: {', '.join(missing)} empty",
               reason_code="incomplete_baseline")
    else:
        e.ok("RULE-020", "Verified beneficiary baseline has account, name and verifier")


def _rule_021(e: RuleTableEmitter, ctx: TransactionContext) -> None:
    pi, vb = ctx.payment_instruction, ctx.verified_beneficiary
    if pi is None or vb is None or pi.account_number.missing or not norm_account(vb.account_number):
        return
    acct = norm_account(pi.account_number.value)
    if not acct or acct == norm_account(vb.account_number):
        return  # unchanged account: nothing to verify here (PAY-002 decides)
    ch = _matching_change(ctx, acct)
    if ch is None:
        return  # no change request on record: PAY-002 already fails it
    problems = []
    if not ch.callback_done:
        problems.append("no callback was done")
    if (ch.callback_phone_source or "").strip().lower() != "master":
        problems.append("callback was not made on the number in the master record")
    if not _has_text(ch.approved_by):
        problems.append("approver is empty")
    if problems:
        e.fail("RULE-021", f"Account change is not verified: {'; '.join(problems)}", reason_code="invalid_verifier")
    else:
        e.ok("RULE-021", f"Account change verified by callback on the master number and approved by {ch.approved_by.strip()}")


def beneficiary_check(ctx: TransactionContext) -> list[Finding]:
    e = RuleTableEmitter("beneficiary", ctx.config, _RULES)
    _rule_020(e, ctx)
    _rule_021(e, ctx)
    return e.findings
