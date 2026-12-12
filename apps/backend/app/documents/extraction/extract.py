"""D01 -- read a file, classify it, extract fields with page/snippet/confidence.

Deterministic extractor for documents that print "Label: value" headers and an
item table (our synthetic set, and many real Excel/PDF templates). For layouts it
cannot read, fields come back missing (value None) -- never guessed -- and an
LLM extractor can be plugged in (llm.py) behind the same interface.

Supported inputs: PDF with text layer, scanned PDF/PNG/JPEG (Tesseract OCR), XLSX.
"""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30


class UnsupportedFile(Exception):
    pass


@dataclass
class Line:
    text: str
    page: int
    conf: float
    cells: Optional[list[str]] = None  # spreadsheet rows keep their cells


@dataclass
class ReadResult:
    kind: str  # pdf_text | pdf_ocr | image_ocr | xlsx
    pages: int
    lines: list[Line] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(l.text for l in self.lines)


# --------------------------------------------------------------------------- #
# readers
# --------------------------------------------------------------------------- #
def sniff(data: bytes) -> str:
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
                if "xl/workbook.xml" in names:
                    if any(n.lower().endswith("vbaproject.bin") for n in names):
                        raise UnsupportedFile("macro-enabled workbooks are not accepted")
                    total = sum(i.file_size for i in z.infolist())
                    if total > 50 * MAX_BYTES:
                        raise UnsupportedFile("archive expands too much (zip bomb guard)")
                    return "xlsx"
        except zipfile.BadZipFile:
            pass
    raise UnsupportedFile("unsupported file type (PDF, PNG, JPEG or XLSX only)")


def read_file(data: bytes) -> ReadResult:
    if len(data) > MAX_BYTES:
        raise UnsupportedFile("file larger than 10 MB")
    kind = sniff(data)
    if kind == "pdf":
        return _read_pdf(data)
    if kind in ("png", "jpeg"):
        return _ocr_image_bytes(data, page=1, kind="image_ocr")
    return _read_xlsx(data)


def _read_pdf(data: bytes) -> ReadResult:
    import pdfplumber

    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as err:  # noqa: BLE001
        raise UnsupportedFile(f"cannot open PDF ({type(err).__name__})") from err
    with pdf:
        if len(pdf.pages) > MAX_PAGES:
            raise UnsupportedFile(f"PDF has more than {MAX_PAGES} pages")
        out = ReadResult(kind="pdf_text", pages=len(pdf.pages))
        for i, page in enumerate(pdf.pages, start=1):
            txt = page.extract_text() or ""
            for t in txt.splitlines():
                if len(t.strip()) > 2:  # drop stray watermark letters
                    out.lines.append(Line(t.strip(), i, 0.97))
        if sum(len(l.text) for l in out.lines) < 40:  # no text layer -> scanned PDF
            res = ReadResult(kind="pdf_ocr", pages=len(pdf.pages))
            for i, page in enumerate(pdf.pages, start=1):
                img = page.to_image(resolution=200).original
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                res.lines += _ocr_image_bytes(buf.getvalue(), page=i, kind="pdf_ocr").lines
            return res
        # the rotated DRAFT watermark is not a line of text; detect it from the chars
        for i, page in enumerate(pdf.pages, start=1):
            big = "".join(ch["text"] for ch in page.chars if ch.get("size", 0) > 40)
            if "DRAFT" in big.replace(" ", "").upper():
                out.lines.append(Line("[watermark] DRAFT", i, 0.97))
        return out


def _ocr_image_bytes(data: bytes, page: int, kind: str) -> ReadResult:
    import pytesseract
    from PIL import Image

    img = Image.open(io.BytesIO(data))
    if img.width * img.height > 40_000_000:
        raise UnsupportedFile("image too large")
    d = pytesseract.image_to_data(img.convert("L"), output_type=pytesseract.Output.DICT, config="--psm 6")
    rows: dict[tuple, list[tuple[str, float]]] = {}
    for i, w in enumerate(d["text"]):
        if not w.strip():
            continue
        k = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        rows.setdefault(k, []).append((w, float(d["conf"][i])))
    res = ReadResult(kind=kind, pages=1)
    for k in sorted(rows):
        words = rows[k]
        confs = [c for _, c in words if c >= 0]
        # weakest word sets the line confidence: one misread digit should send the field to review
        res.lines.append(Line(" ".join(w for w, _ in words), page, round(min(confs) / 100, 3) if confs else 0.5))
    return res


def _read_xlsx(data: bytes) -> ReadResult:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    res = ReadResult(kind="xlsx", pages=len(wb.worksheets))
    for p, ws in enumerate(wb.worksheets, start=1):
        for row in ws.iter_rows(values_only=True):
            cells = ["" if c is None else str(c).strip() for c in row]
            while cells and not cells[-1]:
                cells.pop()
            if any(cells):
                res.lines.append(Line(" ".join(c for c in cells if c), p, 0.99, cells))
    return res


# --------------------------------------------------------------------------- #
# classification
# --------------------------------------------------------------------------- #
TITLE_WORDS = {
    "PO": ["PURCHASE ORDER"],
    "INVOICE": ["COMMERCIAL INVOICE", "TAX INVOICE", "INVOICE"],
    "PACKING_LIST": ["PACKING LIST", "PACKING SLIP"],
    "BILL_OF_LADING": ["BILL OF LADING", "SEA WAYBILL"],
    "PAYMENT_INSTRUCTION": ["PAYMENT INSTRUCTION", "BANK DETAILS", "REMITTANCE INSTRUCTION", "CHANGE OF BANK"],
    "CERT_OF_ORIGIN": ["CERTIFICATE OF ORIGIN"],
}


def classify(rr: ReadResult) -> tuple[str, float]:
    head = [l.text.upper() for l in rr.lines[:6]]
    best, score = "OTHER", 0.0
    for dt, words in TITLE_WORDS.items():
        for w in words:
            for i, t in enumerate(head):
                if w in t:
                    s = (0.97 if i < 2 else 0.85) - (0.1 if w == "INVOICE" and t.strip() != "INVOICE" else 0)
                    if s > score:
                        best, score = dt, s
    if best == "OTHER":
        body = rr.text.upper()
        for dt, words in TITLE_WORDS.items():
            if any(w in body for w in words):
                return dt, 0.6
    return best, round(score, 2)


# --------------------------------------------------------------------------- #
# fields
# --------------------------------------------------------------------------- #
LABELS: dict[str, list[str]] = {
    "po_number": ["Purchase Order No", "PO Number", "PO No", "Order No"],
    "revision": ["Revision", "Rev"],
    "supplier_name": ["Supplier", "Seller", "Shipper", "Exporter"],
    "currency": ["Currency"],
    "incoterms": ["Incoterms", "Terms of Delivery", "Delivery Terms"],
    "invoice_number": ["Invoice Number", "Invoice No", "Inv No"],
    "po_refs": ["PO Reference", "PO Ref", "Order Ref", "Your Order"],
    "shipment_ref": ["Shipment Reference", "Shipment Ref", "Booking No"],
    "invoice_ref": ["Invoice Reference", "Invoice Ref"],
    "consignee": ["Consignee"],
    "packages": ["Total Packages", "No. of Packages", "Total Cartons", "Packages"],
    "net_weight_kg": ["Net Weight (kg)", "Net Weight", "N.W."],
    "gross_weight_kg": ["Gross Weight (kg)", "Gross Weight", "G.W."],
    "bl_number": ["Bill of Lading No", "B/L No", "BL No"],
    "beneficiary_name": ["Beneficiary Name", "Account Name", "Beneficiary"],
    "account_number": ["Account Number", "Account No", "A/C No"],
    "bank_name": ["Bank Name", "Bank"],
    "swift": ["SWIFT Code", "SWIFT", "BIC"],
    "amount": ["Amount Due", "Amount"],
    "sender_email": ["From"],
    "total": ["Grand Total", "Total Amount", "Total"],
}

FIELDS_BY_TYPE = {
    "PO": ["po_number", "revision", "supplier_name", "currency", "incoterms", "total"],
    "INVOICE": ["invoice_number", "po_refs", "shipment_ref", "supplier_name", "currency", "incoterms", "total"],
    "PACKING_LIST": ["invoice_ref", "shipment_ref", "consignee", "packages", "net_weight_kg", "gross_weight_kg"],
    "BILL_OF_LADING": ["bl_number", "shipment_ref", "supplier_name", "consignee", "packages", "gross_weight_kg"],
    "PAYMENT_INSTRUCTION": ["sender_email", "invoice_ref", "beneficiary_name", "account_number", "bank_name",
                            "swift", "currency", "amount"],
    "CERT_OF_ORIGIN": [],
}
NUMERIC = {"total", "net_weight_kg", "gross_weight_kg", "amount"}
INTEGER = {"packages", "revision"}


def parse_number(s: str) -> Optional[Decimal]:
    """'18,850.00' / '18.850,00' / 'USD 1 234.5' -> Decimal; None if not a number."""
    t = re.sub(r"[^\d,.\-]", "", s or "")
    if not t or not re.search(r"\d", t):
        return None
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        parts = t.split(",")
        t = t.replace(",", "") if len(parts[-1]) == 3 and len(parts) > 1 else t.replace(",", ".")
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def _find_label(rr: ReadResult, labels: list[str]) -> Optional[tuple[str, Line]]:
    pats = [re.compile(rf"^\s*{re.escape(lab)}\s*[:#]\s*(.*\S)\s*$", re.I) for lab in sorted(labels, key=len, reverse=True)]
    for line in rr.lines:
        if line.cells and len(line.cells) >= 2 and line.cells[0].rstrip(":").strip().lower() in [l.lower() for l in labels]:
            return line.cells[1], line
        for p in pats:
            mt = p.match(line.text)
            if mt:
                return mt.group(1), line
    return None


def _sourced(value: Any, line: Line, fld: str, conf: Optional[float] = None) -> dict:
    return {"value": value, "confidence": round(conf if conf is not None else line.conf, 3),
            "source": {"page": line.page, "field": fld, "snippet": line.text[:160]}}


_ROW7 = re.compile(r"^(\S+)\s+(\S+)\s+(.+?)\s+([\d.,]+)\s*([A-Za-z]{1,8})\s+([\d.,]+)\s+([\d.,]+)$")
_ROW5 = re.compile(r"^(\S+)\s+(\S+)\s+(.+?)\s+([\d.,]+)\s*([A-Za-z]{1,8})$")
HEAD_SYNONYMS = {
    "line_id": ["no", "line", "#", "item"], "sku": ["sku", "item code", "style", "code", "article"],
    "description": ["description", "goods", "desc"], "qty": ["qty", "quantity"], "unit": ["unit", "uom"],
    "unit_price": ["unit price", "price"], "amount": ["amount", "total", "line total"],
}


def _lines_table(rr: ReadResult) -> list[dict]:
    out: list[dict] = []
    hdr_idx = None
    for i, l in enumerate(rr.lines):
        t = l.text.upper()
        if "SKU" in t and ("QTY" in t or "QUANTITY" in t):
            hdr_idx = i
            break
    if hdr_idx is None:
        return out
    hdr = rr.lines[hdr_idx]
    priced = "PRICE" in hdr.text.upper()
    if hdr.cells:  # spreadsheet: map by header cells
        cols = {}
        for j, h in enumerate(hdr.cells):
            for k, syn in HEAD_SYNONYMS.items():
                if h.strip().lower() in syn and k not in cols:
                    cols[k] = j
        for l in rr.lines[hdr_idx + 1:]:
            if not l.cells or (l.cells[0].lower().startswith("total")):
                break
            get = lambda k: l.cells[cols[k]] if k in cols and cols[k] < len(l.cells) else None  # noqa: E731
            out.append(_row(l, get("line_id"), get("sku"), get("description"), get("qty"), get("unit"),
                            get("unit_price"), get("amount")))
        return out
    for l in rr.lines[hdr_idx + 1:]:
        if l.text.upper().startswith("TOTAL") or ":" in l.text:
            break
        mt = (_ROW7 if priced else _ROW5).match(l.text)
        if not mt:
            continue
        g = mt.groups()
        out.append(_row(l, *g) if priced else _row(l, g[0], g[1], g[2], g[3], g[4], None, None))
    return out


def _row(l: Line, line_id, sku, desc, qty, unit, price, amount) -> dict:
    sku = (sku or "").strip() or None
    tag = sku or line_id or "?"
    r = {"line_id": (line_id or "").strip() or None, "sku": sku, "description": (desc or "").strip() or None}
    for k, raw in (("qty", qty), ("unit_price", price), ("amount", amount)):
        val = parse_number(raw) if raw not in (None, "") else None
        r[k] = _sourced(str(val) if val is not None else None, l, f"{tag}.{k}") if raw is not None else {"value": None}
    r["unit"] = _sourced((unit or "").strip() or None, l, f"{tag}.unit") if unit is not None else {"value": None}
    return r


def extract(data: bytes, filename: str = "") -> dict:
    """File bytes -> extracted document (no doc_id yet; assembly assigns identity and version)."""
    rr = read_file(data)
    doc_type, cls_conf = classify(rr)
    fields: dict[str, Any] = {}
    for f in FIELDS_BY_TYPE.get(doc_type, []):
        hit = _find_label(rr, LABELS[f])
        if hit is None:
            fields[f] = {"value": None}
            continue
        raw, line = hit
        if f in NUMERIC:
            v = parse_number(raw)
            fields[f] = _sourced(str(v) if v is not None else None, line, f, None if v is not None else 0.0)
        elif f in INTEGER:
            v = parse_number(raw)
            fields[f] = _sourced(int(v) if v is not None else None, line, f, None if v is not None else 0.0)
        elif f == "po_refs":
            fields[f] = [x.strip() for x in re.split(r"[,;/]", raw) if x.strip()]
        elif f == "sender_email":
            mt = re.search(r"[\w.+-]+@[\w.-]+", raw)  # keep malformed domains: they are a BEC signal
            fields[f] = mt.group(0).lower() if mt else None
        else:
            fields[f] = _sourced(raw.strip(), line, f)
    lines = _lines_table(rr) if doc_type in ("PO", "INVOICE", "PACKING_LIST") else []
    is_draft = doc_type == "BILL_OF_LADING" and any("DRAFT" in l.text.upper() for l in rr.lines)
    return {
        "doc_type": doc_type,
        "classification_confidence": cls_conf,
        "reader": rr.kind,
        "pages": rr.pages,
        "sha256": hashlib.sha256(data).hexdigest(),
        "filename": filename[-120:],
        "fields": fields,
        "lines": lines,
        "is_draft": is_draft,
        "text_chars": len(rr.text),
    }
