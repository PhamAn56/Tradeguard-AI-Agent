"""D01/D02/C02: read PDF/OCR/XLSX, classify, extract with evidence, assemble, version, upload batches."""

import copy
import io
import json
import os
import shutil
import zipfile
from pathlib import Path

import pytest

import make_fixtures
from app.evaluation.synth import build
from app.evaluation.via_docs import field_accuracy, master_from_case, run_via_documents
from app.documents.normalization.assemble import AssemblyError, assemble, load_master
from app.documents.extraction.extract import UnsupportedFile, extract, parse_number, read_file
from app.documents.parsers.synthetic_render import render_case, render_pdf, render_png_scan

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


def clean():
    return make_fixtures._fix_versions(make_fixtures.clean_case())


def test_parse_number_formats():
    assert str(parse_number("18,850.00")) == "18850.00"
    assert str(parse_number("18.850,00")) == "18850.00"
    assert str(parse_number("USD 1,200")) == "1200"
    assert parse_number("n/a") is None


@pytest.mark.parametrize("fmt", ["pdf", "xlsx"])
def test_text_formats_extract_every_field(fmt):
    ctx = clean()
    ex = [extract(b, n) for n, b in render_case(ctx, fmt).items()]
    got, _, _ = assemble(ex, ctx["tenant_id"], master_from_case(ctx), transaction_id=ctx["transaction_id"])
    ok, tot, wrong = field_accuracy(ctx, got)
    assert ok == tot and tot > 50, wrong


def test_evidence_points_to_page_and_snippet():
    ctx = clean()
    ex = extract(render_pdf("invoice", ctx["invoice"], ctx), "inv.pdf")
    tot = ex["fields"]["total"]
    assert tot["value"] == "18850.00" and tot["source"]["page"] == 1 and "Total" in tot["source"]["snippet"]
    assert ex["lines"][1]["unit_price"]["source"]["field"] == "PL-220.unit_price"


def _skip_if_no_local_tesseract() -> None:
    """Allow local dev without Tesseract to skip OCR tests, while CI MUST always execute them."""
    if not shutil.which("tesseract") and not os.environ.get("CI"):
        pytest.skip("tesseract not installed locally (CI enforces OCR tests)")


def test_scan_ocr_key_fields():
    _skip_if_no_local_tesseract()
    ctx = clean()
    ex = extract(render_png_scan("invoice", ctx["invoice"], ctx), "scan.png")
    assert ex["reader"] == "image_ocr" and ex["doc_type"] == "INVOICE"
    assert ex["fields"]["invoice_number"]["value"] == "INV-APG-2611"
    assert ex["fields"]["total"]["value"] == "18850.00"
    assert all(0 <= v["confidence"] <= 1 for v in ex["fields"].values() if isinstance(v, dict) and "confidence" in v)


def test_missing_field_is_none_not_guessed():
    ctx = clean()
    ctx["invoice"]["incoterms"] = {"value": None}
    ex = extract(render_pdf("invoice", ctx["invoice"], ctx), "inv.pdf")
    assert ex["fields"]["incoterms"] == {"value": None}


def test_draft_bl_detected():
    ctx = clean()
    ctx["bill_of_lading"]["is_draft"] = True
    assert extract(render_pdf("bill_of_lading", ctx["bill_of_lading"], ctx), "bl")["is_draft"]
    _skip_if_no_local_tesseract()
    assert extract(render_png_scan("bill_of_lading", ctx["bill_of_lading"], ctx), "bl")["is_draft"]


def test_rejects_unsupported_and_dangerous_files():
    with pytest.raises(UnsupportedFile):
        read_file(b"MZ\x90\x00 this is an exe")
    with pytest.raises(UnsupportedFile):
        read_file(b"%PDF-1.4 garbage that is not a pdf")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", "<x/>")
        z.writestr("xl/vbaProject.bin", "macro")
    with pytest.raises(UnsupportedFile, match="macro"):
        read_file(buf.getvalue())
    with pytest.raises(UnsupportedFile, match="10 MB"):
        read_file(b"%PDF-" + b"0" * (10 * 1024 * 1024 + 1))


def test_unknown_document_not_used():
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 750, "Lunch menu for Friday")
    c.drawString(72, 730, "Pho, spring rolls, iced tea and other things to eat")
    c.save()
    ctx = clean()
    ex = [extract(buf.getvalue(), "menu.pdf")] + [extract(b, n) for n, b in render_case(ctx).items()]
    _, _, rep = assemble(ex, ctx["tenant_id"], master_from_case(ctx))
    assert rep[0]["status"] == "unclassified"


def test_po_revision_not_in_register_is_not_approved():
    ctx = clean()
    ctx["po"]["version"] = 3  # revision 3 printed, register only approved revision 2
    master = master_from_case(clean())
    ex = [extract(b, n) for n, b in render_case(ctx).items()]
    got, _, _ = assemble(ex, ctx["tenant_id"], master)
    assert got["po"]["version"] == 3 and got["po"]["approved"] is False


def test_supplier_and_terms_come_from_master_not_documents():
    ctx = clean()
    ex = [extract(b, n) for n, b in render_case(ctx).items()]
    got, _, _ = assemble(ex, ctx["tenant_id"], load_master("t-harbourline", FIX / "master"))
    assert got["supplier_id"] == "SUP-VN-ANPHU"
    assert got["verified_beneficiary"]["account_number"] == "0071001234567"


def test_two_different_invoices_in_one_batch_is_ambiguous():
    a, b = clean(), clean()
    b["invoice"]["invoice_number"]["value"] = "INV-OTHER-1"
    ex = [extract(render_pdf("invoice", a["invoice"], a), "a.pdf"), extract(render_pdf("invoice", b["invoice"], b), "b.pdf")]
    with pytest.raises(AssemblyError, match="two different"):
        assemble(ex, a["tenant_id"], master_from_case(a))


def test_versions_increment_only_when_bytes_change():
    ctx = clean()
    ex = [extract(b, n) for n, b in render_case(ctx).items()]
    _, reg, _ = assemble(ex, ctx["tenant_id"], master_from_case(ctx))
    same, reg2, rep = assemble(ex[1:2], ctx["tenant_id"], master_from_case(ctx), previous=reg)
    assert rep[0]["version"] == 1
    ctx2 = copy.deepcopy(ctx)
    ctx2["invoice"]["lines"][0]["unit_price"]["value"] = "3.30"
    ex2 = extract(render_pdf("invoice", ctx2["invoice"], ctx2), "inv_v2.pdf")
    got, _, rep = assemble([ex2], ctx["tenant_id"], master_from_case(ctx), previous=reg2)
    assert rep[0]["version"] == 2 and got["invoice"]["version"] == 2
    assert got["invoice"]["total"]["source"]["doc_version"] == 2


def test_synthetic_dev_via_pdf_matches_labels():
    cases = [c for c in build() if c["split"] == "dev"][::3]
    r = run_via_documents(cases, "pdf")
    assert r["field_accuracy"] == 1.0 and r["status_accuracy"] == 1.0, r["mismatches"]


# ---------------------------------------------------------------- API (C02)
fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.api.v1.endpoints.web import create_app  # noqa: E402


def pdfs(folder):
    return [("files", (p.name, p.read_bytes(), "application/pdf")) for p in sorted((FIX / "pdf" / folder).glob("*"))]


def test_batch_upload_revision_and_file_access(tmp_path):
    cl = TestClient(create_app(str(tmp_path / "t.sqlite")))
    r = cl.post("/api/batches", files=pdfs("case2_mismatch"))
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["run"]["decision"] == "blocked" and job["transaction_id"] == "TX-INV-APG-2612"
    assert {f["doc_type"] for f in job["files"]} == {"PO", "INVOICE", "PACKING_LIST", "BILL_OF_LADING", "PAYMENT_INSTRUCTION"}
    # same upload again -> same job, no duplicate run
    assert cl.post("/api/batches", files=pdfs("case2_mismatch")).json()["deduplicated"]
    # revision with corrected invoice, B/L and payment instruction
    r2 = cl.post("/api/batches", files=pdfs("case2_revision"), data={"revision_of": "TX-INV-APG-2612"}).json()
    assert r2["run"]["decision"] == "ready_for_approval" and r2["run"]["supersedes"] == job["run_id"]
    d = cl.get(f"/api/runs/{r2['run_id']}").json()
    inv = next(x for x in d["docs"] if x["key"] == "invoice")
    assert inv["version"] == 2 and inv["file"]["reader"] == "pdf_text"
    assert cl.get(f"/api/files/{inv['file']['sha256']}").headers["content-type"] == "application/pdf"
    assert cl.get(f"/api/files/{inv['file']['sha256']}", headers={"X-Tenant-Id": "t-other"}).status_code == 404


def test_batch_rejects_junk(tmp_path):
    cl = TestClient(create_app(str(tmp_path / "t.sqlite")))
    r = cl.post("/api/batches", files=[("files", ("evil.pdf", b"MZ\x90\x00", "application/pdf"))])
    assert r.status_code == 422 and r.json()["job"]["files"][0]["status"] == "rejected"
