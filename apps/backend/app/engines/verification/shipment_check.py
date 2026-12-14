"""E02 -- shipment_check: Packing List vs B/L, cross-document references, completeness."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from app.engines.normalize import dec_str, convert_qty, name_similarity, norm_code, within_pct
from app.schemas.transaction import DocType, Finding, Severity, Sourced, TransactionContext
from app.engines.base import Emitter
from app.engines.matching.document_check import line_key, match_line


def shipment_check(ctx: TransactionContext) -> list[Finding]:
    cfg = ctx.config
    e = Emitter("shipment", cfg)
    inv, pl, bl = ctx.invoice, ctx.packing_list, ctx.bill_of_lading

    # SHP-010 required documents -------------------------------------------
    present = {d.doc_type for d in ctx.all_docs()}
    required = list(dict.fromkeys(cfg.required_documents))
    if cfg.co_required and DocType.CERT_OF_ORIGIN not in required:
        required.append(DocType.CERT_OF_ORIGIN)
    for dt in required:
        if dt in present:
            e.ok("SHP-010", f"{dt.value} present", subject=dt.value)
        else:
            sev = Severity.CRITICAL if dt == DocType.INVOICE else None
            e.fail("SHP-010", f"Required document missing: {dt.value}", subject=dt.value,
                   reason_code="missing_document", severity=sev)

    # SHP-011 final vs draft B/L ---------------------------------------------
    if bl is not None:
        if bl.is_draft:
            e.abstain("SHP-011", "Only a draft B/L is on file; confirm terms allow payment before final B/L",
                      sources=[bl.bl_number], reason_code="draft_document")
        else:
            e.ok("SHP-011", "B/L is final", sources=[bl.bl_number])

    # SHP-005 shipment reference consistency ----------------------------------
    refs: list[tuple[str, Sourced]] = []
    for name, doc in (("invoice", inv), ("packing_list", pl), ("bill_of_lading", bl)):
        if doc is not None and not doc.shipment_ref.missing:
            refs.append((name, doc.shipment_ref))
    if len(refs) >= 2:
        if len({norm_code(s.value) for _, s in refs}) == 1:
            e.ok("SHP-005", "Shipment reference consistent", subject="shipment_ref", sources=[s for _, s in refs])
        else:
            e.fail("SHP-005", "Shipment reference differs between documents", subject="shipment_ref",
                   actual="; ".join(f"{n}={s.value}" for n, s in refs), sources=[s for _, s in refs])
    elif sum(d is not None for d in (inv, pl, bl)) >= 2:
        e.abstain("SHP-005", "Shipment reference missing on at least one document", subject="shipment_ref",
                  sources=[s for _, s in refs], reason_code="missing_field")
    if inv is not None and pl is not None:
        if e.require("SHP-005", subject="pl_invoice_ref", pl_invoice_ref=pl.invoice_ref,
                     invoice_number=inv.invoice_number):
            if norm_code(pl.invoice_ref.value) == norm_code(inv.invoice_number.value):
                e.ok("SHP-005", "Packing list refers to this invoice", subject="pl_invoice_ref",
                     sources=[pl.invoice_ref, inv.invoice_number])
            else:
                e.fail("SHP-005", "Packing list refers to a different invoice", subject="pl_invoice_ref",
                       expected=inv.invoice_number, actual=pl.invoice_ref,
                       sources=[pl.invoice_ref, inv.invoice_number])

    if pl is not None and bl is not None:
        # SHP-001 packages
        if e.require("SHP-001", pl_packages=pl.packages, bl_packages=bl.packages):
            if int(pl.packages.value) == int(bl.packages.value):
                e.ok("SHP-001", "Package count matches", sources=[pl.packages, bl.packages])
            else:
                e.fail("SHP-001", "Package count on PL differs from B/L", expected=pl.packages,
                       actual=bl.packages, sources=[pl.packages, bl.packages])
        # SHP-002 gross weight
        if e.require("SHP-002", pl_gross=pl.gross_weight_kg, bl_gross=bl.gross_weight_kg):
            if within_pct(bl.gross_weight_kg.value, pl.gross_weight_kg.value, cfg.weight_tolerance_pct):
                e.ok("SHP-002", "Gross weight matches within tolerance",
                     sources=[pl.gross_weight_kg, bl.gross_weight_kg])
            else:
                e.fail("SHP-002", f"Gross weight differs by more than {cfg.weight_tolerance_pct}%",
                       expected=pl.gross_weight_kg, actual=bl.gross_weight_kg,
                       sources=[pl.gross_weight_kg, bl.gross_weight_kg])
        # SHP-004 consignee
        if e.require("SHP-004", pl_consignee=pl.consignee, bl_consignee=bl.consignee):
            sim = name_similarity(pl.consignee.value, bl.consignee.value)
            srcs = [pl.consignee, bl.consignee]
            if sim == 1.0:
                e.ok("SHP-004", "Consignee matches", sources=srcs)
            elif sim >= cfg.name_similarity_review:
                e.abstain("SHP-004", f"Consignee names similar but not identical (score {sim:.2f})",
                          expected=pl.consignee, actual=bl.consignee, sources=srcs, reason_code="ambiguous")
            else:
                e.fail("SHP-004", "Consignee on B/L differs from packing list", expected=pl.consignee,
                       actual=bl.consignee, sources=srcs)

    # SHP-003 net <= gross ------------------------------------------------------
    if pl is not None and e.require("SHP-003", net=pl.net_weight_kg, gross=pl.gross_weight_kg):
        if pl.net_weight_kg.value <= pl.gross_weight_kg.value:
            e.ok("SHP-003", "Net weight <= gross weight", sources=[pl.net_weight_kg, pl.gross_weight_kg])
        else:
            e.fail("SHP-003", "Net weight exceeds gross weight", expected=f"<= {pl.gross_weight_kg.value}",
                   actual=pl.net_weight_kg, sources=[pl.net_weight_kg, pl.gross_weight_kg])

    # SHP-006 PL qty per item vs invoice --------------------------------------
    if pl is not None and inv is not None:
        if not pl.lines:
            e.abstain("SHP-006", "Packing list is not itemised; per-item qty not compared",
                      severity=Severity.INFO, reason_code="not_itemised")
        else:
            inv_qty: dict[str, Decimal] = defaultdict(Decimal)
            inv_unit: dict[str, str] = {}
            usable = True
            for il in inv.lines:
                if il.qty.missing or il.unit.missing:
                    usable = False
                    continue
                k = line_key(il)
                prev = inv_unit.setdefault(k, il.unit.value)
                f = convert_qty(Decimal(1), il.unit.value, prev)
                if f is None:
                    usable = False
                    continue
                inv_qty[k] += il.qty.value * f
            inv_lines_by_key = {line_key(il): il for il in inv.lines}
            for idx, pll in enumerate(pl.lines, start=1):
                subj = f"PL line {idx} ({pll.sku or pll.line_id or '?'})"
                il, status = match_line(pll, list(inv_lines_by_key.values()))
                if status != "ok":
                    e.abstain("SHP-006", "PL item could not be matched to one invoice line", subject=subj,
                              reason_code="ambiguous" if status != "none" else "unmatched")
                    continue
                k = line_key(il)
                if not usable or k not in inv_qty:
                    e.abstain("SHP-006", "Invoice qty for this item not readable", subject=subj,
                              reason_code="missing_field")
                    continue
                if not e.require("SHP-006", subject=subj, pl_qty=pll.qty, pl_unit=pll.unit):
                    continue
                f = convert_qty(Decimal(1), pll.unit.value, inv_unit[k])
                if f is None:
                    e.fail("SHP-006", "PL unit not convertible to invoice unit", subject=subj,
                           expected=inv_unit[k], actual=pll.unit, sources=[pll.unit])
                    continue
                pl_q = pll.qty.value * f
                if within_pct(pl_q, inv_qty[k], cfg.qty_tolerance_pct):
                    e.ok("SHP-006", "PL qty matches invoice", subject=subj, sources=[pll.qty, il.qty])
                else:
                    e.fail("SHP-006", "PL qty differs from invoice qty", subject=subj,
                           expected=dec_str(inv_qty[k]), actual=dec_str(pl_q), sources=[pll.qty, il.qty])

    return e.findings
