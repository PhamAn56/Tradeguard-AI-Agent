"""E01 -- document_check: approved PO vs Commercial Invoice.

Deterministic. Never concludes an error from missing or uncertain data: those
become ABSTAIN findings that route to human review.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Optional

from app.engines.normalize import dec_str, convert_qty, money, norm_code, within_pct
from app.schemas.transaction import Evidence, Finding, LineItem, Severity, Sourced, TransactionContext
from app.engines.base import Emitter


def line_key(line: LineItem) -> str:
    return norm_code(line.line_id) or norm_code(line.sku) or "?"


def match_line(inv: LineItem, po_lines: list[LineItem]) -> tuple[Optional[LineItem], str]:
    """Return (po_line, status) with status in ok | none | ambiguous | conflict.

    Order: line_id -> SKU -> alias. Never fuzzy-matches descriptions.
    """
    inv_id, inv_sku = norm_code(inv.line_id), norm_code(inv.sku)
    inv_aliases = {norm_code(a) for a in inv.aliases} | ({inv_sku} if inv_sku else set())

    if inv_id:
        by_id = [p for p in po_lines if norm_code(p.line_id) == inv_id]
        if len(by_id) == 1:
            p = by_id[0]
            if inv_sku and norm_code(p.sku) and norm_code(p.sku) != inv_sku and inv_sku not in {
                norm_code(a) for a in p.aliases
            }:
                return None, "conflict"  # same line number, different item
            return p, "ok"
        if len(by_id) > 1:
            return None, "ambiguous"

    if inv_sku:
        by_sku = [p for p in po_lines if norm_code(p.sku) == inv_sku]
        if len(by_sku) == 1:
            return by_sku[0], "ok"
        if len(by_sku) > 1:
            return None, "ambiguous"

    if inv_aliases:
        by_alias = [
            p for p in po_lines
            if ({norm_code(a) for a in p.aliases} | {norm_code(p.sku)}) & inv_aliases - {""}
        ]
        if len(by_alias) == 1:
            return by_alias[0], "ok"
        if len(by_alias) > 1:
            return None, "ambiguous"
    return None, "none"


def _doc_ev(doc_id: str, version: int) -> Evidence:
    return Evidence(doc_id=doc_id, doc_version=version)


def document_check(ctx: TransactionContext) -> list[Finding]:
    cfg = ctx.config
    e = Emitter("document", cfg)
    po, inv = ctx.po, ctx.invoice

    # DOC-001 approved baseline --------------------------------------------
    if po is None:
        e.fail("DOC-001", "No PO in context; payment cannot be checked against a baseline",
               reason_code="missing_baseline")
        return e.findings
    if not po.approved:
        e.fail("DOC-001", "PO version in context is not marked approved; latest version is not assumed approved",
               subject=f"{po.doc_id}@v{po.version}", reason_code="unapproved_baseline",
               extra_evidence=[_doc_ev(po.doc_id, po.version)])
        return e.findings
    e.ok("DOC-001", f"Approved PO {po.doc_id} v{po.version} used as baseline",
         extra_evidence=[_doc_ev(po.doc_id, po.version)])

    if inv is None:
        return e.findings  # absence handled by SHP-010 (required documents)

    # DOC-002 invoice references PO -----------------------------------------
    if e.require("DOC-002", po_number=po.po_number):
        if not inv.po_refs:
            e.abstain("DOC-002", "Invoice does not state a PO reference", reason_code="missing_field",
                      extra_evidence=[_doc_ev(inv.doc_id, inv.version)])
        elif norm_code(po.po_number.value) in {norm_code(r) for r in inv.po_refs}:
            e.ok("DOC-002", "Invoice references the approved PO", sources=[po.po_number])
        else:
            e.fail("DOC-002", "Invoice references a different PO", expected=po.po_number,
                   actual=", ".join(inv.po_refs), sources=[po.po_number],
                   extra_evidence=[_doc_ev(inv.doc_id, inv.version)])

    # DOC-010 currency ------------------------------------------------------
    if e.require("DOC-010", po_currency=po.currency, invoice_currency=inv.currency):
        if norm_code(po.currency.value) == norm_code(inv.currency.value):
            e.ok("DOC-010", "Currency matches", sources=[po.currency, inv.currency])
        else:
            e.fail("DOC-010", "Invoice currency differs from PO", expected=po.currency,
                   actual=inv.currency, sources=[po.currency, inv.currency])

    # DOC-011 incoterms (term code must match; named place differences -> review)
    if e.require("DOC-011", po_incoterms=po.incoterms, invoice_incoterms=inv.incoterms):
        pt, it = po.incoterms.value.strip().split(), inv.incoterms.value.strip().split()
        pcode, icode = pt[0].upper(), it[0].upper()
        pplace, iplace = norm_code(" ".join(pt[1:])), norm_code(" ".join(it[1:]))
        srcs = [po.incoterms, inv.incoterms]
        if pcode != icode:
            e.fail("DOC-011", "Incoterms rule differs", expected=po.incoterms, actual=inv.incoterms, sources=srcs)
        elif pplace and iplace and pplace != iplace:
            e.abstain("DOC-011", "Same Incoterms rule, named place written differently; confirm",
                      expected=po.incoterms, actual=inv.incoterms, sources=srcs, reason_code="ambiguous")
        else:
            e.ok("DOC-011", "Incoterms match", sources=srcs)

    # Lines -----------------------------------------------------------------
    po_by_key = {line_key(p): p for p in po.lines}
    billed_in_po_unit: dict[str, Decimal] = defaultdict(Decimal)
    qty_sources: dict[str, list[Sourced]] = defaultdict(list)
    qty_blocked: set[str] = set()  # PO lines where a matched invoice line could not be quantified
    line_amounts_ok = True
    line_sum = Decimal(0)

    for idx, il in enumerate(inv.lines, start=1):
        subj = f"inv line {idx} ({il.sku or il.line_id or '?'})"
        p, status = match_line(il, po.lines)
        if status == "none":
            e.fail("DOC-020", "Invoice line not found on approved PO", subject=subj,
                   actual=il.sku or il.description, sources=[il.qty])
            line_amounts_ok &= _check_amount(e, il, subj, cfg)
            if not il.amount.missing:
                line_sum += il.amount.value
            continue
        if status in ("ambiguous", "conflict"):
            msg = ("Invoice line matches more than one PO line" if status == "ambiguous"
                   else "Line number matches a PO line with a different SKU")
            e.abstain("DOC-020", msg, subject=subj, sources=[il.qty], reason_code="ambiguous")
            line_amounts_ok &= _check_amount(e, il, subj, cfg)
            if not il.amount.missing:
                line_sum += il.amount.value
            continue
        pk = line_key(p)
        e.ok("DOC-020", f"Matched to PO line {pk}", subject=subj)

        # DOC-022 unit
        factor: Optional[Decimal] = None
        if e.require("DOC-022", subject=subj, invoice_unit=il.unit, po_unit=p.unit):
            factor = convert_qty(Decimal(1), il.unit.value, p.unit.value)
            if factor is None:
                e.fail("DOC-022", "Invoice unit not convertible to PO unit", subject=subj,
                       expected=p.unit, actual=il.unit, sources=[p.unit, il.unit])
            else:
                msg = "Unit matches" if factor == 1 else f"Unit converted ({il.unit.value} -> {p.unit.value} x{factor})"
                e.ok("DOC-022", msg, subject=subj, sources=[p.unit, il.unit])

        # quantity accumulation for DOC-021
        if factor is not None and not il.qty.missing and (
            il.qty.confidence is None or il.qty.confidence >= cfg.min_confidence
        ):
            billed_in_po_unit[pk] += il.qty.value * factor
            qty_sources[pk].append(il.qty)
        else:
            qty_blocked.add(pk)

        # DOC-023 unit price vs PO
        if factor is not None and e.require("DOC-023", subject=subj, invoice_price=il.unit_price,
                                            po_price=p.unit_price):
            inv_price_po_unit = il.unit_price.value / factor
            po_price = p.unit_price.value
            same = (
                within_pct(inv_price_po_unit, po_price, cfg.price_tolerance_pct)
                or abs(inv_price_po_unit - po_price) < Decimal("0.00005")
            )
            if same:
                e.ok("DOC-023", "Unit price matches PO", subject=subj, sources=[p.unit_price, il.unit_price])
            else:
                e.fail("DOC-023", "Unit price differs from approved PO", subject=subj,
                       expected=po_price, actual=dec_str(inv_price_po_unit),
                       sources=[p.unit_price, il.unit_price])

        # DOC-024 arithmetic
        line_amounts_ok &= _check_amount(e, il, subj, cfg)
        if not il.amount.missing:
            line_sum += il.amount.value

    # DOC-021 qty per PO line (after summing split invoice lines)
    for pk, p in po_by_key.items():
        subj = f"PO line {pk} ({p.sku or '?'})"
        if pk in qty_blocked:
            e.abstain("DOC-021", "Invoiced qty for this PO line could not be quantified", subject=subj,
                      reason_code="missing_field")
            continue
        if p.qty.missing:
            e.abstain("DOC-021", "PO line has no qty", subject=subj, sources=[p.qty], reason_code="missing_field")
            continue
        billed = billed_in_po_unit.get(pk, Decimal(0))
        prior = ctx.prior_invoiced_qty.get(pk, Decimal(0))
        remaining = p.qty.value - prior
        srcs = [p.qty, *qty_sources.get(pk, [])]
        upper = remaining * (1 + cfg.qty_tolerance_pct / Decimal(100))
        if billed > upper:
            e.fail("DOC-021", "Invoiced qty exceeds remaining PO qty", subject=subj,
                   expected=f"<= {dec_str(remaining)}", actual=dec_str(billed), sources=srcs)
        elif billed < remaining:
            if cfg.partial_shipment_allowed:
                e.ok("DOC-021", f"Partial shipment: {dec_str(billed)} of {dec_str(remaining)} remaining",
                     subject=subj, sources=srcs, reason_code="partial_shipment")
            else:
                e.fail("DOC-021", "Invoiced qty below PO qty and partial shipment not allowed", subject=subj,
                       expected=dec_str(remaining), actual=dec_str(billed), sources=srcs)
        else:
            e.ok("DOC-021", "Invoiced qty within PO", subject=subj, sources=srcs)

    # DOC-025 total = sum of lines ---------------------------------------------
    if e.require("DOC-025", invoice_total=inv.total):
        if not line_amounts_ok or any(l.amount.missing for l in inv.lines):
            e.abstain("DOC-025", "Some line amounts unreadable; total not verified", reason_code="missing_field",
                      sources=[inv.total])
        elif abs(money(line_sum) - inv.total.value) <= cfg.amount_abs_tolerance:
            e.ok("DOC-025", "Invoice total equals sum of lines", sources=[inv.total])
        else:
            e.fail("DOC-025", "Invoice total differs from sum of lines", expected=money(line_sum),
                   actual=inv.total, sources=[inv.total])

    # DOC-026 total within PO remaining value -----------------------------------
    po_total = po.total
    if po_total.missing and po.lines and all(not l.amount.missing for l in po.lines):
        po_total = Sourced(value=sum((l.amount.value for l in po.lines), Decimal(0)))
    if e.require("DOC-026", po_total=po_total, invoice_total=inv.total):
        remaining_value = po_total.value - ctx.prior_invoiced_amount
        if inv.total.value > remaining_value + cfg.amount_abs_tolerance:
            e.fail("DOC-026", "Invoice total exceeds remaining PO value", expected=f"<= {money(remaining_value)}",
                   actual=inv.total, sources=[po_total, inv.total], severity=Severity.CRITICAL)
        else:
            e.ok("DOC-026", "Invoice total within remaining PO value", sources=[po_total, inv.total])

    return e.findings


def _check_amount(e: Emitter, il: LineItem, subj: str, cfg) -> bool:
    if not e.require("DOC-024", subject=subj, qty=il.qty, unit_price=il.unit_price, amount=il.amount):
        return False
    calc = money(il.qty.value * il.unit_price.value)
    if abs(calc - il.amount.value) <= cfg.amount_abs_tolerance:
        e.ok("DOC-024", "Line amount = qty x price", subject=subj, sources=[il.amount])
        return True
    e.fail("DOC-024", "Line amount does not equal qty x unit price", subject=subj, expected=calc,
           actual=il.amount, sources=[il.qty, il.unit_price, il.amount])
    return True  # amount is readable; arithmetic error already reported
