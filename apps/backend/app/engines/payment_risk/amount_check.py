"""E03b -- amount_check: Payment Request, Payment History and amount due (S4-04, V2 path only).

Rules (BRD v1.3 section 8): RULE-035 (request complete, supplier and invoice consistent), RULE-024
(currency), RULE-025 (amount = due portion - deposit - already paid), RULE-036 (invoice not already
paid or requested).

On the V2 path this tool is the only place that judges amounts. The amount due is computed ONCE
(``amount_due``) and used for the Payment Request and, when there is one, the payment instruction
(PI amount must equal both the request and the amount due). The runner therefore drops V1 ``PAY-006``
from payment_check's findings; ``payment_check.py`` itself is unchanged so the V1 baseline stays
reproducible.

Pure function, no LLM, no I/O. The caller loads ``ctx.other_payment_requests`` (the runner, from the
store) before calling; ``None`` there means "not looked up" and RULE-036 abstains. A missing request,
history, supplier or lookup is never read as zero or as "nothing paid / no duplicate" (RULE-029).

Data that cannot be trusted is refused, not repaired: a deposit percentage outside 0..100, a paid item
that is not strictly positive (refunds, credit notes and adjustments are not supported yet), deposit
items that do not add up to the deposit in the terms, a supplier that cannot be determined or that
differs between transaction, approved PO, verified beneficiary and request.

Duplicates are only claimed "within the data the system holds" (BRD 8.4); messages say so and never
accuse anyone of fraud.

Amount due = invoice total - deposit (``payment_terms.deposit_pct`` of the total) - earlier non-deposit
payments in the history. Items of kind ``deposit`` are not deducted a second time.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional

from app.engines.base import RuleTableEmitter
from app.engines.normalize import dec_str, money, norm_code
from app.schemas.transaction import (
    Evidence, Finding, Outcome, PaidKind, PaymentRequestView, Severity, TransactionContext,
)

C, M = Severity.CRITICAL, Severity.MAJOR
# Level and version per rule. Kept here (engines must not import policies); a test checks they
# agree with app.policies.catalog.
_RULES = {
    "RULE-035": SimpleNamespace(severity=C, version="1"),
    "RULE-024": SimpleNamespace(severity=M, version="1"),
    "RULE-025": SimpleNamespace(severity=C, version="1"),
    "RULE-036": SimpleNamespace(severity=C, version="1"),
}
PR_SUBJECT = "payment_request"
PI_SUBJECT = "payment_instruction"


class _AmountEmitter(RuleTableEmitter):
    def __init__(self, cfg):
        super().__init__("amount", cfg, _RULES)


@dataclass(frozen=True)
class Problem:
    """Why a value cannot be used: ABSTAIN (cannot decide) or FAIL (data contradicts itself)."""

    outcome: Outcome
    reason: str
    message: str


def _abstain(reason: str, message: str) -> Problem:
    return Problem(Outcome.ABSTAIN, reason, message)


def _blank(v: Optional[str]) -> bool:
    return v is None or not v.strip()


def _ev(pr: Optional[PaymentRequestView]) -> list[Evidence]:
    return [Evidence(doc_id=f"payment_request:{pr.id}", field="payment_request")] if pr and pr.id else []


def _emit(e: _AmountEmitter, rule_id: str, p: Problem, **kw) -> None:
    (e.fail if p.outcome == Outcome.FAIL else e.abstain)(rule_id, p.message, reason_code=p.reason, **kw)


# ---- supplier --------------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SupplierResolution:
    supplier: Optional[str]
    problem: Optional[Problem]


def resolve_supplier(ctx: TransactionContext) -> SupplierResolution:
    """Supplier from the trusted parts of the context; they and the request must all agree.

    Trusted: the transaction, the approved PO and the verified beneficiary. At least one must name a
    supplier, and no two named suppliers (the request's included) may differ."""
    trusted = [("transaction", ctx.supplier_id), ("approved PO", ctx.po.supplier_id if ctx.po else None),
               ("verified beneficiary", ctx.verified_beneficiary.supplier_id if ctx.verified_beneficiary else None)]
    named = [(n, v) for n, v in trusted if not _blank(v)]
    if not named:
        return SupplierResolution(None, _abstain(
            "supplier_unresolved", "Supplier cannot be determined: neither the transaction, the approved PO "
                                   "nor the verified beneficiary names one"))
    pr = ctx.payment_request
    claims = named + ([("payment request", pr.supplier_id)] if pr and not _blank(pr.supplier_id) else [])
    if len({norm_code(v) for _, v in claims}) > 1:
        shown = ", ".join(f"{n}={v}" for n, v in claims)
        return SupplierResolution(None, Problem(Outcome.FAIL, "supplier_conflict",
                                                f"Supplier differs between sources: {shown}"))
    return SupplierResolution(named[0][1], None)


# ---- payment history and amount due ------------------------------------------------------------ #
def _target_ref(ctx: TransactionContext) -> str:
    """Normalised invoice reference the history and the duplicate check are keyed on."""
    pr, inv = ctx.payment_request, ctx.invoice
    if pr is not None and not _blank(pr.invoice_ref):
        return norm_code(pr.invoice_ref)
    if inv is not None and not inv.invoice_number.missing:
        return norm_code(inv.invoice_number.value)
    return ""


def _deposit_pct_problem(ctx: TransactionContext) -> Optional[Problem]:
    pct = ctx.payment_terms.deposit_pct
    if not (Decimal(0) <= pct <= Decimal(100)):
        return _abstain("invalid_deposit_pct", f"Deposit percentage {dec_str(pct)} in the payment terms is outside 0..100")
    return None


def history_problem(ctx: TransactionContext) -> Optional[Problem]:
    """None if the payment history is a usable, consistent record for this invoice."""
    hist = ctx.payment_history
    if hist is None:
        return _abstain("missing_payment_history",
                        "No payment history on file for this invoice; paid or requested status is unknown")
    ref = _target_ref(ctx)
    if not ref or norm_code(hist.invoice_ref) != ref:
        return _abstain("history_mismatch", "Payment history is for a different invoice reference")
    if any(i.kind == PaidKind.UNSUPPORTED for i in hist.paid_items):
        return _abstain("unsupported_history_kind", "Payment history has an adjustment, refund or credit note; "
                                                    "its sign is not guessed, so the amount due is not computed")
    bad = [i for i in hist.paid_items if i.amount <= 0]
    if bad:
        return _abstain("invalid_history", "Payment history has an item that is not a positive amount "
                                           "(refunds, credit notes and adjustments are not supported)")
    if hist.confirmed_none_paid and hist.paid_items:
        return _abstain("conflicting_history", "Payment history says nothing was paid but lists payments")
    if not hist.confirmed_none_paid and not hist.paid_items:
        return _abstain("incomplete_history", "Payment history neither lists payments nor confirms that none were made")
    if _blank(hist.source) or _blank(hist.confirmed_by):
        return _abstain("unconfirmed_history", "Payment history has no source or confirming person")
    deposits = sum((i.amount for i in hist.paid_items if i.kind == PaidKind.DEPOSIT), Decimal(0))
    if deposits > 0:
        pct, inv = ctx.payment_terms.deposit_pct, ctx.invoice
        if pct <= 0:
            return _abstain("conflicting_history", "Payment history records a deposit but the terms require none")
        if inv is not None and not inv.total.missing:
            expected = money(inv.total.value * pct / Decimal(100))
            if abs(deposits - expected) > ctx.config.amount_abs_tolerance:
                return _abstain("conflicting_history", f"Deposits in the payment history ({dec_str(deposits)}) differ "
                                                       f"from the deposit in the terms ({dec_str(expected)})")
    return None


def _invoice_currency(ctx: TransactionContext) -> Optional[str]:
    inv, vb = ctx.invoice, ctx.verified_beneficiary
    if inv is not None and not inv.currency.missing:
        return inv.currency.value
    if vb is not None and vb.currency:
        return vb.currency
    return None


@dataclass(frozen=True)
class AmountDue:
    value: Optional[Decimal]
    currency: Optional[str]
    problem: Optional[Problem]
    deposit_pct: Decimal = Decimal(0)
    paid: Decimal = Decimal(0)  # earlier non-deposit payments


def amount_due(ctx: TransactionContext) -> AmountDue:
    """The amount due, computed once: total - deposit - earlier payments. ``problem`` if it cannot be."""
    inv, hist, cfg = ctx.invoice, ctx.payment_history, ctx.config

    def no(p: Problem) -> AmountDue:
        return AmountDue(None, None, p)

    if inv is None or inv.total.missing:
        return no(_abstain("missing_field", "Cannot evaluate: missing invoice_total"))
    if inv.total.confidence is not None and inv.total.confidence < cfg.min_confidence:
        return no(_abstain("low_confidence", "Cannot evaluate: low extraction confidence on invoice_total"))
    if p := _deposit_pct_problem(ctx):
        return no(p)
    if p := history_problem(ctx):
        return no(p)
    currency = _invoice_currency(ctx)
    if currency is None:
        return no(_abstain("currency_unavailable", "No invoice or master currency to compute the amount due in"))
    paid = Decimal(0)
    for it in hist.paid_items:
        if norm_code(it.currency) != norm_code(currency):
            return no(_abstain("currency_mismatch", "A recorded payment is in another currency; amount due is not computed"))
        if it.kind != PaidKind.DEPOSIT:
            paid += it.amount
    pct = ctx.payment_terms.deposit_pct
    value = money(inv.total.value - money(inv.total.value * pct / Decimal(100)) - paid)
    return AmountDue(value, currency, None, pct, paid)


# ---- rules ------------------------------------------------------------------------------------- #
def _rule_035(e: _AmountEmitter, ctx: TransactionContext) -> None:
    pr, inv = ctx.payment_request, ctx.invoice
    if pr is None:
        e.abstain("RULE-035", "No payment request on file; there is nothing to approve",
                  reason_code="missing_payment_request")
        return
    ev = _ev(pr)
    missing = [n for n, v in (("id", pr.id), ("supplier_id", pr.supplier_id), ("invoice_ref", pr.invoice_ref),
                              ("currency", pr.currency), ("due_basis", pr.due_basis),
                              ("beneficiary_ref", pr.beneficiary_ref)) if _blank(v)]
    if pr.amount is None:
        missing.append("amount")
    if missing:
        e.fail("RULE-035", f"Payment request is incomplete: missing {', '.join(missing)}",
               reason_code="incomplete_payment_request", extra_evidence=ev)
        return
    if pr.amount <= 0:
        e.fail("RULE-035", "Payment request amount must be greater than zero", actual=dec_str(pr.amount),
               reason_code="invalid_amount", extra_evidence=ev)
        return
    problems, undecided = [], []
    sup = resolve_supplier(ctx)
    if sup.problem is not None:
        (problems if sup.problem.outcome == Outcome.FAIL else undecided).append(sup.problem)
    if inv is None or inv.invoice_number.missing:
        undecided.append(_abstain("missing_field", "Cannot confirm the request's invoice_ref: invoice number not available"))
    elif not e.require("RULE-035", invoice_number=inv.invoice_number):
        return  # require() already abstained (low confidence)
    elif norm_code(pr.invoice_ref) != norm_code(inv.invoice_number.value):
        problems.append(Problem(Outcome.FAIL, "inconsistent_payment_request",
                                "invoice_ref differs from the invoice being checked"))
    if problems:
        first = problems[0]
        e.fail("RULE-035", "; ".join(p.message for p in problems), reason_code=first.reason, extra_evidence=ev)
    elif undecided:
        _emit(e, "RULE-035", undecided[0], extra_evidence=ev)
    else:
        e.ok("RULE-035", "Payment request has amount, currency, due basis, beneficiary; supplier and invoice are "
                         "consistent", extra_evidence=ev)


def _rule_036(e: _AmountEmitter, ctx: TransactionContext) -> None:
    pr, others = ctx.payment_request, ctx.other_payment_requests
    ref, sup, ev = _target_ref(ctx), resolve_supplier(ctx), _ev(pr)
    if others is not None and ref and sup.supplier is not None:
        dups = [o for o in others if (pr is None or o.id != pr.id) and norm_code(o.invoice_ref) == ref
                and norm_code(o.supplier_id) == norm_code(sup.supplier)]
        if dups:
            ids = ", ".join(sorted(o.id or "?" for o in dups))
            e.fail("RULE-036", f"Invoice already appears in earlier payment request(s) {ids} "
                               "in the data the system holds", reason_code="duplicate_invoice", extra_evidence=ev)
            return
    if p := history_problem(ctx):
        _emit(e, "RULE-036", p, extra_evidence=ev)
        return
    if sup.problem is not None:
        _emit(e, "RULE-036", Problem(Outcome.ABSTAIN, sup.problem.reason,
                                     f"Duplicates cannot be ruled out: {sup.problem.message}"), extra_evidence=ev)
        return
    if others is None:
        e.abstain("RULE-036", "Earlier payment requests were not looked up; duplicates cannot be ruled out",
                  reason_code="lookup_not_performed", extra_evidence=ev)
        return
    h = ctx.payment_history
    e.ok("RULE-036", f"No earlier payment or request found in the data the system holds "
                     f"(history from {h.source}, confirmed by {h.confirmed_by})", extra_evidence=ev)


def _rule_024(e: _AmountEmitter, ctx: TransactionContext) -> None:
    pr = ctx.payment_request
    if pr is None:
        e.abstain("RULE-024", "No payment request to compare currency", subject=PR_SUBJECT,
                  reason_code="missing_payment_request")
        return
    expected = _invoice_currency(ctx)
    if _blank(pr.currency) or expected is None:
        e.abstain("RULE-024", "Currency of the request or of the invoice is not available", subject=PR_SUBJECT,
                  reason_code="missing_field", extra_evidence=_ev(pr))
    elif norm_code(pr.currency) == norm_code(expected):
        e.ok("RULE-024", "Payment request currency matches the invoice", subject=PR_SUBJECT, extra_evidence=_ev(pr))
    else:
        e.fail("RULE-024", "Payment request currency differs from the invoice", subject=PR_SUBJECT,
               expected=expected, actual=pr.currency, extra_evidence=_ev(pr))


def _near(a: Decimal, b: Decimal, tol: Decimal) -> bool:
    return abs(a - b) <= tol


def _double_deposit(amount: Decimal, due: AmountDue, ctx: TransactionContext) -> bool:
    total = ctx.invoice.total.value
    return due.deposit_pct > 0 and _near(amount, money(total - due.paid), ctx.config.amount_abs_tolerance)


def _rule_025(e: _AmountEmitter, ctx: TransactionContext) -> None:
    pr, pi, inv = ctx.payment_request, ctx.payment_instruction, ctx.invoice
    due, tol = amount_due(ctx), ctx.config.amount_abs_tolerance
    src = [inv.total] if inv is not None else []

    # -- the Payment Request ---------------------------------------------------------------------
    kw = dict(subject=PR_SUBJECT, extra_evidence=_ev(pr))
    if pr is None or pr.amount is None:
        e.abstain("RULE-025", "No payment request amount to check", reason_code="missing_payment_request", **kw)
    elif due.problem is not None:
        _emit(e, "RULE-025", due.problem, sources=src, **kw)
    elif _blank(pr.currency) or norm_code(pr.currency) != norm_code(due.currency):
        e.abstain("RULE-025", "Amounts are not compared: the request currency differs from the invoice or is missing",
                  reason_code="currency_unavailable", sources=src, **kw)
    elif _near(pr.amount, due.value, tol):
        e.ok("RULE-025", f"Amount equals the amount due ({dec_str(due.value)})", sources=src, **kw)
    elif _double_deposit(pr.amount, due, ctx):
        e.fail("RULE-025", f"Amount ignores the {dec_str(due.deposit_pct)}% deposit (possible double payment of the deposit)",
               expected=dec_str(due.value), actual=dec_str(pr.amount), sources=src, **kw)
    else:
        e.fail("RULE-025", "Amount differs from the amount due (due portion - deposit - amounts already paid)",
               expected=dec_str(due.value), actual=dec_str(pr.amount), sources=src, **kw)

    # -- the payment instruction (if any): must equal the request and the amount due ----------------
    if pi is None:
        return
    kw = dict(subject=PI_SUBJECT)
    if not e.require("RULE-025", subject=PI_SUBJECT, instruction_amount=pi.amount):  # abstains if unreadable
        return
    if due.problem is not None:
        _emit(e, "RULE-025", due.problem, sources=[pi.amount, *src], **kw)
    elif not pi.currency.missing and norm_code(pi.currency.value) != norm_code(due.currency):
        e.abstain("RULE-025", "Instruction amount is not compared: its currency differs from the invoice (see RULE-024)",
                  reason_code="currency_mismatch", sources=[pi.amount, pi.currency], **kw)
    else:
        amt, why = pi.amount.value, []
        if pr is not None and pr.amount is not None and not _near(amt, pr.amount, tol):
            why.append(f"differs from the payment request amount ({dec_str(pr.amount)})")
        if not _near(amt, due.value, tol):
            why.append("ignores the deposit (possible double payment of the deposit)" if _double_deposit(amt, due, ctx)
                       else f"differs from the amount due ({dec_str(due.value)})")
        if why:
            e.fail("RULE-025", f"Payment instruction amount {'; '.join(why)}", expected=dec_str(due.value),
                   actual=pi.amount, sources=[pi.amount, *src], **kw)
        else:
            e.ok("RULE-025", "Payment instruction amount equals the payment request and the amount due",
                 sources=[pi.amount, *src], **kw)


def amount_check(ctx: TransactionContext) -> list[Finding]:
    e = _AmountEmitter(ctx.config)
    _rule_035(e, ctx)
    _rule_024(e, ctx)
    _rule_025(e, ctx)
    _rule_036(e, ctx)
    return e.findings
