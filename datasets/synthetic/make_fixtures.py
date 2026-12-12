"""Generate the 3 demo cases (+ a revised version for recheck) as JSON.

SYNTHETIC DATA. Companies, accounts and documents are invented.
Run:  python datasets/synthetic/make_fixtures.py
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

OUT = Path(__file__).parent


def src(value, doc, page, field, conf=0.97):
    return {"value": value, "source": {"doc_id": doc, "doc_version": 1, "page": page, "field": field},
            "confidence": conf}


def line(doc, page, line_id, sku, desc, qty, unit, price, amount):
    return {
        "line_id": line_id, "sku": sku, "description": desc,
        "qty": src(qty, doc, page, f"{sku}.qty"),
        "unit": src(unit, doc, page, f"{sku}.unit"),
        "unit_price": src(price, doc, page, f"{sku}.unit_price") if price is not None else None,
        "amount": src(amount, doc, page, f"{sku}.amount") if amount is not None else None,
    }


def strip_none(d):
    if isinstance(d, dict):
        return {k: strip_none(v) for k, v in d.items() if v is not None}
    if isinstance(d, list):
        return [strip_none(x) for x in d]
    return d


T = "t-harbourline"
LINES = [("1", "TS-100", "Cotton T-shirt", "2000", "PCS", "3.20", "6400.00"),
         ("2", "PL-220", "Pique polo", "1200", "PCS", "5.75", "6900.00"),
         ("3", "JK-310", "Padded jacket", "300", "PCS", "18.50", "5550.00")]


def clean_case():
    po_id, inv_id, pl_id, bl_id, pi_id = "doc-po-118", "doc-inv-2611", "doc-pl-2611", "doc-bl-2611", "doc-pi-2611"
    return strip_none({
        "tenant_id": T,
        "transaction_id": "TX-2026-0001",
        "supplier_id": "SUP-VN-ANPHU",
        "po": {
            "doc_id": po_id, "tenant_id": T, "version": 2, "approved": True, "approved_by": "merch.lead@harbourline.hk",
            "supplier_id": "SUP-VN-ANPHU",
            "po_number": src("PO-HL-2026-118", po_id, 1, "po_number"),
            "currency": src("USD", po_id, 1, "currency"),
            "incoterms": src("FOB Hai Phong", po_id, 1, "incoterms"),
            "lines": [line(po_id, 1, *l) for l in LINES],
            "total": src("18850.00", po_id, 1, "total"),
        },
        "invoice": {
            "doc_id": inv_id, "tenant_id": T,
            "invoice_number": src("INV-APG-2611", inv_id, 1, "invoice_number"),
            "po_refs": ["PO-HL-2026-118"],
            "shipment_ref": src("HPH-HKG-2611", inv_id, 1, "shipment_ref"),
            "currency": src("USD", inv_id, 1, "currency"),
            "incoterms": src("FOB HAIPHONG", inv_id, 1, "incoterms"),
            "lines": [line(inv_id, 1, *l) for l in LINES],
            "total": src("18850.00", inv_id, 1, "total"),
        },
        "packing_list": {
            "doc_id": pl_id, "tenant_id": T,
            "invoice_ref": src("INV-APG-2611", pl_id, 1, "invoice_ref"),
            "shipment_ref": src("HPH-HKG-2611", pl_id, 1, "shipment_ref"),
            "consignee": src("Harbour Line Trading Limited", pl_id, 1, "consignee"),
            "packages": src(120, pl_id, 1, "packages"),
            "net_weight_kg": src("1850.50", pl_id, 1, "net_weight"),
            "gross_weight_kg": src("2010.00", pl_id, 1, "gross_weight"),
            "lines": [line(pl_id, 1, l[0], l[1], l[2], l[3], l[4], None, None) for l in LINES],
        },
        "bill_of_lading": {
            "doc_id": bl_id, "tenant_id": T,
            "bl_number": src("HPHHKG2611001", bl_id, 1, "bl_number"),
            "shipment_ref": src("HPH-HKG-2611", bl_id, 1, "shipment_ref"),
            "consignee": src("HARBOUR LINE TRADING LTD.", bl_id, 1, "consignee"),
            "packages": src(120, bl_id, 1, "packages"),
            "gross_weight_kg": src("2010.0", bl_id, 1, "gross_weight"),
            "is_draft": False,
        },
        "payment_instruction": {
            "doc_id": pi_id, "tenant_id": T,
            "beneficiary_name": src("An Phu Garment Co., Ltd", pi_id, 1, "beneficiary_name"),
            "account_number": src("0071 0012 3456 7", pi_id, 1, "account_number"),
            "bank_name": src("Vietcombank", pi_id, 1, "bank_name"),
            "swift": src("BFTVVNVX", pi_id, 1, "swift"),
            "currency": src("USD", pi_id, 1, "currency"),
            "amount": src("13195.00", pi_id, 1, "amount"),
            "channel": "email",
            "sender_email": "accounts@anphugarment.com.vn",
        },
        "verified_beneficiary": {
            "supplier_id": "SUP-VN-ANPHU",
            "beneficiary_name": "AN PHU GARMENT COMPANY LIMITED",
            "account_number": "0071001234567",
            "swift": "BFTVVNVX",
            "bank_name": "Vietcombank",
            "currency": "USD",
            "allowed_email_domains": ["anphugarment.com.vn"],
            "verified_by": "ap.lead@harbourline.hk",
            "method": "callback to phone number on supplier master",
        },
        "payment_terms": {"method": "TT", "deposit_pct": "30", "deposit_received": True,
                          "balance_condition": "against copy B/L"},
    })


def _fix_versions(case):
    """Evidence must point at the document version it came from."""
    for key in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction"):
        doc = case.get(key)
        if doc:
            for ev in _walk_sources(doc):
                if ev is not doc:
                    ev["doc_version"] = doc.get("version", 1)
    return case


def mismatch_case():
    c = copy.deepcopy(clean_case())
    c["transaction_id"] = "TX-2026-0002"
    polo = c["invoice"]["lines"][1]
    polo["unit_price"]["value"] = "5.95"     # price above PO
    polo["amount"]["value"] = "7140.00"
    c["invoice"]["total"]["value"] = "19090.00"
    c["bill_of_lading"]["packages"]["value"] = 118  # 2 cartons short on B/L
    c["payment_instruction"]["amount"]["value"] = "13363.00"  # 70% of 19090
    return c


def mismatch_revised_case():
    """Supplier re-issues invoice v2 at PO price and carrier corrects B/L."""
    c = copy.deepcopy(clean_case())
    c["transaction_id"] = "TX-2026-0002"
    c["invoice"]["version"] = 2
    c["bill_of_lading"]["version"] = 2
    return _fix_versions(c)


def beneficiary_change_case():
    c = copy.deepcopy(clean_case())
    c["transaction_id"] = "TX-2026-0003"
    pi = c["payment_instruction"]
    pi["account_number"]["value"] = "1903 5566 7788 99"
    pi["bank_name"]["value"] = "Techcombank"
    pi["swift"]["value"] = "VTCBVNVX"
    pi["sender_email"] = "accounts@anphu-garment.com.vn"  # look-alike domain
    c["beneficiary_changes"] = [{
        "supplier_id": "SUP-VN-ANPHU",
        "new_account_number": "19035566778899",
        "new_swift": "VTCBVNVX",
        "callback_done": False,
    }]
    return c


def _walk_sources(d):
    if isinstance(d, dict):
        if "doc_id" in d and "doc_version" in d:
            yield d
        for v in d.values():
            yield from _walk_sources(v)
    elif isinstance(d, list):
        for x in d:
            yield from _walk_sources(x)


CASES = {
    "case1_clean.json": clean_case,
    "case2_mismatch.json": mismatch_case,
    "case2_mismatch_revised.json": mismatch_revised_case,
    "case3_beneficiary_change.json": beneficiary_change_case,
}

if __name__ == "__main__":
    for name, fn in CASES.items():
        (OUT / name).write_text(json.dumps(_fix_versions(fn()), indent=2, ensure_ascii=False))
        print("wrote", name)
