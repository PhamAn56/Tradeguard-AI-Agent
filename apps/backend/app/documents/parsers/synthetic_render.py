"""Render a synthetic transaction context as realistic source files (PDF, scanned PNG, XLSX).

Used for the demo (upload real PDFs) and to measure extraction accuracy (D01).
SYNTHETIC DATA ONLY.
"""

from __future__ import annotations

import io
from decimal import Decimal
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

TITLES = {"po": "PURCHASE ORDER", "invoice": "COMMERCIAL INVOICE", "packing_list": "PACKING LIST",
          "bill_of_lading": "BILL OF LADING", "payment_instruction": "PAYMENT INSTRUCTION"}


def _v(x: Any) -> Any:
    return x.get("value") if isinstance(x, dict) else x


def _num(x: Any, places: int = 2) -> str:
    v = _v(x)
    if v is None:
        return ""
    d = Decimal(str(v))
    return f"{d:,.{places}f}"


def _qty(x: Any) -> str:
    v = _v(x)
    if v is None:
        return ""
    d = Decimal(str(v))
    return f"{d:,.0f}" if d == d.to_integral() else f"{d:,.2f}"


def header_fields(key: str, doc: dict, ctx: dict) -> list[tuple[str, str]]:
    """Label/value pairs in the order they appear on the document. None values are left off (missing)."""
    vb = ctx.get("verified_beneficiary") or {}
    seller = (ctx.get("payment_instruction") or {}).get("beneficiary_name") or vb.get("beneficiary_name")
    F: list[tuple[str, Any]] = []
    if key == "po":
        F = [("PO No", _v(doc.get("po_number"))), ("Revision", doc.get("version")),
             ("Supplier", _v(seller)), ("Currency", _v(doc.get("currency"))),
             ("Incoterms", _v(doc.get("incoterms")))]
    elif key == "invoice":
        F = [("Invoice No", _v(doc.get("invoice_number"))), ("PO Ref", ", ".join(doc.get("po_refs") or []) or None),
             ("Shipment Ref", _v(doc.get("shipment_ref"))), ("Seller", _v(seller)),
             ("Buyer", "Harbour Line Trading Limited"), ("Currency", _v(doc.get("currency"))),
             ("Incoterms", _v(doc.get("incoterms")))]
    elif key == "packing_list":
        F = [("Invoice Ref", _v(doc.get("invoice_ref"))), ("Shipment Ref", _v(doc.get("shipment_ref"))),
             ("Consignee", _v(doc.get("consignee"))), ("Total Packages", _v(doc.get("packages"))),
             ("Net Weight (kg)", _num(doc.get("net_weight_kg")) or None),
             ("Gross Weight (kg)", _num(doc.get("gross_weight_kg")) or None)]
    elif key == "bill_of_lading":
        F = [("B/L No", _v(doc.get("bl_number"))), ("Shipment Ref", _v(doc.get("shipment_ref"))),
             ("Shipper", _v(seller)), ("Consignee", _v(doc.get("consignee"))),
             ("No. of Packages", _v(doc.get("packages"))),
             ("Gross Weight (kg)", _num(doc.get("gross_weight_kg")) or None),
             ("Port of Loading", "Hai Phong, Vietnam"), ("Port of Discharge", "Hong Kong"),
             ("Status", "DRAFT - FOR APPROVAL" if doc.get("is_draft") else None)]
    elif key == "payment_instruction":
        F = [("From", doc.get("sender_email")), ("Invoice Ref", _v((ctx.get("invoice") or {}).get("invoice_number"))),
             ("Beneficiary Name", _v(doc.get("beneficiary_name"))), ("Account No", _v(doc.get("account_number"))),
             ("Bank", _v(doc.get("bank_name"))), ("SWIFT", _v(doc.get("swift"))),
             ("Currency", _v(doc.get("currency"))), ("Amount", _num(doc.get("amount")) or None)]
    return [(k, str(v)) for k, v in F if v not in (None, "")]


def line_rows(key: str, doc: dict) -> tuple[list[str], list[list[str]]]:
    lines = doc.get("lines") or []
    if not lines:
        return [], []
    if key == "packing_list":
        head = ["No", "SKU", "Description", "Qty", "Unit"]
        rows = [[l.get("line_id") or str(i + 1), l.get("sku") or "", l.get("description") or "",
                 _qty(l.get("qty")), _v(l.get("unit")) or ""] for i, l in enumerate(lines)]
    else:
        head = ["No", "SKU", "Description", "Qty", "Unit", "Unit Price", "Amount"]
        rows = [[l.get("line_id") or str(i + 1), l.get("sku") or "", l.get("description") or "",
                 _qty(l.get("qty")), _v(l.get("unit")) or "", _num(l.get("unit_price"), 4).rstrip("0").rstrip(".")
                 if _v(l.get("unit_price")) is not None else "", _num(l.get("amount"))] for i, l in enumerate(lines)]
    return head, rows


def render_pdf(key: str, doc: dict, ctx: dict) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    x0, y = 18 * mm, H - 22 * mm
    c.setTitle(TITLES[key])
    if key == "bill_of_lading" and doc.get("is_draft"):
        c.saveState()
        c.setFillColor(colors.Color(0.85, 0.2, 0.2, alpha=0.18))
        c.setFont("Helvetica-Bold", 96)
        c.translate(W / 2, H / 2)
        c.rotate(35)
        c.drawCentredString(0, 0, "DRAFT")
        c.restoreState()
    c.setFont("Helvetica-Bold", 18)
    c.drawString(x0, y, TITLES[key])
    c.setFont("Helvetica", 8)
    c.setFillColor(colors.grey)
    c.drawRightString(W - x0, y + 2, "SYNTHETIC DOCUMENT - TRADEGUARD DEMO")
    c.setFillColor(colors.black)
    y -= 6 * mm
    c.setLineWidth(1.2)
    c.line(x0, y, W - x0, y)
    y -= 9 * mm
    c.setFont("Helvetica", 10)
    for label, val in header_fields(key, doc, ctx):
        c.setFont("Helvetica-Bold", 10)
        c.drawString(x0, y, f"{label}:")
        c.setFont("Helvetica", 10)
        c.drawString(x0 + 45 * mm, y, val)
        y -= 6.5 * mm
    head, rows = line_rows(key, doc)
    if head:
        y -= 4 * mm
        widths = [12, 26, 50, 22, 18, 24, 28] if len(head) == 7 else [12, 30, 78, 26, 22]
        xs = [x0]
        for w in widths[:-1]:
            xs.append(xs[-1] + w * mm)
        right = {3, 5, 6}
        c.setFont("Helvetica-Bold", 9)
        for i, h in enumerate(head):
            if i in right:
                c.drawRightString(xs[i] + widths[i] * mm - 2, y, h)
            elif i == 4:
                c.drawString(xs[i] + 3 * mm, y, h)
            else:
                c.drawString(xs[i], y, h)
        y -= 2.5 * mm
        c.line(x0, y, W - x0, y)
        y -= 5 * mm
        c.setFont("Helvetica", 9)
        for r in rows:
            for i, cell in enumerate(r):
                if i in right:
                    c.drawRightString(xs[i] + widths[i] * mm - 2, y, cell)
                elif i == 4:
                    c.drawString(xs[i] + 3 * mm, y, cell)
                else:
                    c.drawString(xs[i], y, cell[:34])
            y -= 6 * mm
        c.line(x0, y + 3 * mm, W - x0, y + 3 * mm)
    if key in ("po", "invoice") and _v(doc.get("total")) is not None:
        y -= 4 * mm
        c.setFont("Helvetica-Bold", 11)
        c.drawRightString(W - x0, y, f"Total: {_num(doc.get('total'))}")
    if key == "payment_instruction":
        y -= 8 * mm
        c.setFont("Helvetica", 9)
        c.drawString(x0, y, "Please remit the balance to the account above. Kindly confirm by return email.")
    c.showPage()
    c.save()
    return buf.getvalue()


def render_png_scan(key: str, doc: dict, ctx: dict) -> bytes:
    """A 'scanned' page: the PDF content drawn as an image with a little noise and skew."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    W, H = 1654, 2339  # A4 @ 200 dpi
    img = Image.new("L", (W, H), 250)
    d = ImageDraw.Draw(img)
    try:
        fb = ImageFont.truetype("DejaVuSans-Bold.ttf", 46)
        f = ImageFont.truetype("DejaVuSans.ttf", 30)
        fbs = ImageFont.truetype("DejaVuSans-Bold.ttf", 30)
    except OSError:
        fb = f = fbs = ImageFont.load_default()
    y = 140
    d.text((140, y), TITLES[key], font=fb, fill=20)
    y += 90
    d.line((140, y, W - 140, y), fill=40, width=3)
    y += 50
    for label, val in header_fields(key, doc, ctx):
        d.text((140, y), f"{label}:", font=fbs, fill=25)
        d.text((560, y), val, font=f, fill=25)
        y += 56
    head, rows = line_rows(key, doc)
    if head:
        y += 30
        cols = [140, 230, 470, 940, 1080, 1220, 1400][: len(head)]
        for i, h in enumerate(head):
            d.text((cols[i], y), h, font=fbs, fill=25)
        y += 50
        for r in rows:
            for i, cell in enumerate(r):
                d.text((cols[i], y), cell[:20], font=f, fill=30)
            y += 50
    if key in ("po", "invoice") and _v(doc.get("total")) is not None:
        d.text((1150, y + 40), f"Total: {_num(doc.get('total'))}", font=fbs, fill=20)
    img = img.rotate(0.6, fillcolor=250, expand=False).filter(ImageFilter.GaussianBlur(0.6))
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def render_xlsx(key: str, doc: dict, ctx: dict) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = TITLES[key][:31]
    ws.append([TITLES[key]])
    for label, val in header_fields(key, doc, ctx):
        ws.append([f"{label}:", val])
    head, rows = line_rows(key, doc)
    if head:
        ws.append([])
        ws.append(head)
        for r in rows:
            ws.append(r)
    if key in ("po", "invoice") and _v(doc.get("total")) is not None:
        ws.append(["Total:", _num(doc.get("total"))])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def render_case(ctx: dict, fmt: str = "pdf") -> dict[str, bytes]:
    """{filename: bytes} for every document in the context."""
    fn = {"pdf": render_pdf, "png": render_png_scan, "xlsx": render_xlsx}[fmt]
    out = {}
    for key in TITLES:
        doc = ctx.get(key)
        if doc:
            ver = doc.get("version", 1)
            out[f"{key}_v{ver}.{fmt}"] = fn(key, doc, ctx)
    return out
