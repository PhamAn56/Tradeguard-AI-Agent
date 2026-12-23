"""Generate the PDF demo set + tenant master data (SYNTHETIC).

datasets/synthetic/pdf/case1_clean/*.pdf               -> ready
datasets/synthetic/pdf/case2_mismatch/*.pdf            -> blocked
datasets/synthetic/pdf/case2_revision/*.pdf            -> corrected invoice, B/L and payment instruction; upload as revision -> ready
datasets/synthetic/pdf/case3_beneficiary_change/*.pdf  -> blocked (BEC)
datasets/synthetic/eml/case{2,3}_*/*.eml                -> emails to upload together with the PDFs of that case
datasets/synthetic/pdf/scanned_invoice_case1.png       -> OCR path
datasets/synthetic/master/t-harbourline.json           -> verified beneficiaries, PO approval register, terms

Run:  python datasets/synthetic/make_pdf_demo.py
"""

from __future__ import annotations

import copy
import json
import sys
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[1] / "apps" / "backend"))
sys.path.insert(0, str(HERE))

import make_fixtures  # noqa: E402
from app.evaluation.synth import SUPPLIERS  # noqa: E402
from app.documents.parsers.synthetic_render import render_case, render_png_scan  # noqa: E402

TERMS = {"method": "TT", "deposit_pct": "30", "deposit_received": True, "balance_condition": "against copy B/L"}


def renumber(ctx: dict, k: int) -> dict:
    """Give each demo case its own PO / invoice / shipment numbers."""
    c = copy.deepcopy(ctx)
    po, inv, shp, bl = f"PO-HL-2026-{117 + k}", f"INV-APG-{2610 + k}", f"HPH-HKG-{2610 + k}", f"HPHHKG{2610 + k}001"
    c["po"]["po_number"]["value"] = po
    c["invoice"]["invoice_number"]["value"] = inv
    c["invoice"]["po_refs"] = [po]
    for d in ("invoice", "packing_list", "bill_of_lading"):
        if c.get(d):
            c[d]["shipment_ref"]["value"] = shp
    c["packing_list"]["invoice_ref"]["value"] = inv
    c["bill_of_lading"]["bl_number"]["value"] = bl
    return c


def write(folder: Path, files: dict[str, bytes], only: tuple[str, ...] = ()) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*"):
        old.unlink()
    for name, data in files.items():
        if not only or name.split("_v")[0] in only:
            (folder / name).write_bytes(data)


def write_emails() -> None:
    for k, case in ((2, "case2_mismatch"), (3, "case3_beneficiary_change")):
        folder = HERE / "eml" / case
        folder.mkdir(parents=True, exist_ok=True)
        text = (HERE / "emails" / f"TX-2026-000{k}.json").read_text(encoding="utf-8")
        text = text.replace("PO-HL-2026-118", f"PO-HL-2026-{117 + k}").replace("INV-APG-2611", f"INV-APG-{2610 + k}")
        for m in json.loads(text)["emails"]:
            msg = EmailMessage()
            for h in ("from", "to", "subject"):
                msg[h.capitalize()] = m[h]
            msg["Date"] = datetime.fromisoformat(m["date"])
            msg.set_content(m["body"])
            (folder / f"{m['email_id']}.eml").write_bytes(msg.as_bytes())


def main() -> None:
    write_emails()
    out = HERE / "pdf"
    c1 = renumber(make_fixtures.clean_case(), 1)
    c2 = renumber(make_fixtures.mismatch_case(), 2)
    c2r = renumber(make_fixtures.mismatch_revised_case(), 2)
    c2r["payment_instruction"]["version"] = 2  # supplier re-sends the instruction with the corrected amount
    c3 = renumber(make_fixtures.beneficiary_change_case(), 3)
    write(out / "case1_clean", render_case(c1))
    write(out / "case2_mismatch", render_case(c2))
    write(out / "case2_revision", render_case(c2r), only=("invoice", "bill_of_lading", "payment_instruction"))
    write(out / "case3_beneficiary_change", render_case(c3))
    (out / "scanned_invoice_case1.png").write_bytes(render_png_scan("invoice", c1["invoice"], c1))

    vb = make_fixtures.clean_case()["verified_beneficiary"]
    suppliers = [{"supplier_id": vb["supplier_id"], "names": [vb["beneficiary_name"], "An Phu Garment Co., Ltd"],
                  "verified_beneficiary": vb, "payment_terms": TERMS}]
    for sid, legal, short, domain, bank, swift, acct in SUPPLIERS:
        if sid == vb["supplier_id"]:
            continue
        suppliers.append({"supplier_id": sid, "names": [legal, short], "payment_terms": TERMS,
                          "verified_beneficiary": {"supplier_id": sid, "beneficiary_name": legal, "account_number": acct,
                                                   "swift": swift, "bank_name": bank, "currency": "USD",
                                                   "allowed_email_domains": [domain],
                                                   "method": "callback to phone number on supplier master"}})
    master = {
        "tenant_id": "t-harbourline",
        "note": "SYNTHETIC master data. In production this comes from the buyer's ERP / vendor master, maintained outside TradeGuard.",
        "suppliers": suppliers,
        "approved_pos": [{"po_number": f"PO-HL-2026-{117 + k}", "version": 2, "supplier_id": vb["supplier_id"],
                          "approved_by": "merch.lead@harbourline.hk", "payment_terms": TERMS} for k in (1, 2, 3)],
        "beneficiary_changes": make_fixtures.beneficiary_change_case()["beneficiary_changes"],
    }
    (HERE / "master").mkdir(exist_ok=True)
    (HERE / "master" / "t-harbourline.json").write_text(json.dumps(master, indent=2), encoding="utf-8")
    print("PDF demo set and master data written")


if __name__ == "__main__":
    main()
