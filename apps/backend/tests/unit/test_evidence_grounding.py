"""S1-05 Unit Tests: Evidence Grounding (RULE-039/040) & SKILL-001 Registry Integration."""

from __future__ import annotations

import io
import json
from pathlib import Path

from reportlab.pdfgen import canvas

from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.providers.base import ModelTurn, ToolCall
from app.agents.runtime.service import TOOLS
from app.documents.extraction.extract import Line, ReadResult
from app.documents.extraction.grounding import (
    enforce_grounding_on_extracted,
    verify_email_evidence,
    verify_extracted_document,
    verify_field,
)
from app.documents.extraction.hybrid import extract_hybrid
from app.repositories.store import RunStore
from app.skills.registry.loader import active_skills, load_skills
from app.tools.registry.case_tools import CaseWorkspace

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


def _simple_pdf(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica", 10)
    y = 760
    for line in lines:
        c.drawString(40, y, line)
        y -= 16
    c.save()
    return buf.getvalue()


class FixedProvider:
    name = "mock"
    model = "mock-haiku"

    def __init__(self, payload: dict):
        self.payload = payload

    def complete(self, system, messages, tools):
        return ModelTurn(
            tool_calls=[ToolCall(id="tc1", name="record_extracted_document", input=self.payload)],
            tokens_in=400,
            tokens_out=90,
        )


def test_llm_hallucination_detected_and_quarantined():
    pdf = _simple_pdf([
        "PAYMENT INSTRUCTION",
        "Beneficiary: An Phu Garment Co., Ltd",
        "Account Number: 0071 0012 3456 7",
        "SWIFT: BFTVVNVX",
        "Currency: USD",
        "Payable Sum: 9,310.00",
    ])
    # LLM hallucinates a different account number and SWIFT and tries to pass fake source_text
    provider = FixedProvider(
        {
            "doc_type": "PAYMENT_INSTRUCTION",
            "classification_confidence": 0.96,
            "fields": {
                "amount": {"value": "9310.00", "page": 1, "confidence": 0.95},
                "account_number": {"value": "99998888777766", "page": 1, "confidence": 0.99},
                "swift": {"value": "FAKEVNVX", "page": 1, "confidence": 0.99},
            },
        }
    )
    res = extract_hybrid(pdf, "pi.pdf", tenant_id="t-harbourline", provider=provider)
    # Deterministic parser already got account_number/swift accurately; test direct hallucination via verify_extracted_document
    fake_ex = {
        "sha256": "abc123",
        "fields": {
            "account_number": {"value": "99998888777766", "source": {"page": 1, "snippet": "Account: 99998888777766"}},
            "swift": {"value": "FAKEVNVX", "source": {"page": 1, "snippet": "SWIFT: FAKEVNVX"}},
            "amount": {"value": "9310.00", "source": {"page": 1}},
        },
    }
    gfs = verify_extracted_document(fake_ex, res.raw_read, doc_id="doc-pi-1", doc_version=1)
    by_name = {g.name: g for g in gfs}
    assert by_name["account_number"].grounded is False and by_name["account_number"].abstained is True
    assert by_name["swift"].grounded is False and by_name["swift"].abstained is True
    assert by_name["amount"].grounded is True and by_name["amount"].abstained is False

    enforce_grounding_on_extracted(fake_ex, gfs)
    # Hallucinated values MUST be quarantined (value=None) so mandatory checks never PASS them
    assert fake_ex["fields"]["account_number"]["value"] is None
    assert fake_ex["fields"]["account_number"]["abstained"] is True
    assert fake_ex["fields"]["swift"]["value"] is None
    assert fake_ex["fields"]["amount"]["value"] == "9310.00"


def test_wrong_page_or_wrong_document_version_rejected():
    rr = ReadResult(
        kind="pdf_text",
        pages=2,
        lines=[
            Line(text="COMMERCIAL INVOICE", page=1, conf=1.0),
            Line(text="Invoice No: INV-2026-01", page=1, conf=1.0),
            Line(text="Total: USD 12,500.00", page=2, conf=1.0),
        ],
    )
    # Claiming total is on page 1 when it is on page 2 -> MUST abstain
    wrong_page = verify_field(
        name="total", value="12500.00", raw_read=rr, doc_id="doc-inv-1", doc_version=2, claimed_page=1
    )
    assert wrong_page.grounded is False and wrong_page.abstained is True

    # Correct page 2 -> grounded
    right_page = verify_field(
        name="total", value="12500.00", raw_read=rr, doc_id="doc-inv-1", doc_version=2, claimed_page=2
    )
    assert right_page.grounded is True and right_page.abstained is False

    # Wrong doc_version or wrong doc_id -> MUST abstain
    wrong_ver = verify_field(
        name="total", value="12500.00", raw_read=rr, doc_id="doc-inv-1", doc_version=2,
        claimed_page=2, claimed_doc_version=1
    )
    assert wrong_ver.grounded is False and wrong_ver.abstained is True

    wrong_doc = verify_field(
        name="total", value="12500.00", raw_read=rr, doc_id="doc-inv-1", doc_version=2,
        claimed_page=2, claimed_doc_id="doc-inv-OTHER"
    )
    assert wrong_doc.grounded is False and wrong_doc.abstained is True


def test_subtotal_not_confused_with_total():
    rr = ReadResult(
        kind="pdf_text",
        pages=1,
        lines=[
            Line(text="Subtotal: USD 10,000.00", page=1, conf=1.0),
            Line(text="Freight: USD 1,500.00", page=1, conf=1.0),
            Line(text="Grand Total: USD 11,500.00", page=1, conf=1.0),
        ],
    )
    # Extracting subtotal 10000.00 as `total` MUST be rejected
    bad_total = verify_field(name="total", value="10000.00", raw_read=rr, doc_id="doc-inv-1", claimed_page=1)
    assert bad_total.grounded is False and bad_total.abstained is True

    # Extracting actual Grand Total 11500.00 -> grounded
    good_total = verify_field(name="total", value="11500.00", raw_read=rr, doc_id="doc-inv-1", claimed_page=1)
    assert good_total.grounded is True and good_total.abstained is False


def test_account_number_not_confused_with_phone_or_wrong_currency():
    rr = ReadResult(
        kind="pdf_text",
        pages=1,
        lines=[
            Line(text="Tel: 842838224410", page=1, conf=1.0),
            Line(text="Beneficiary Account: 0071 0012 3456 7", page=1, conf=1.0),
            Line(text="SWIFT: BFTVVNVX", page=1, conf=1.0),
            Line(text="Currency: USD", page=1, conf=1.0),
        ],
    )
    # Phone digits must NOT ground account_number
    phone_as_acct = verify_field(name="account_number", value="842838224410", raw_read=rr, doc_id="pi-1", claimed_page=1)
    assert phone_as_acct.grounded is False and phone_as_acct.abstained is True

    # Real account number with formatting spaces -> grounded
    real_acct = verify_field(name="account_number", value="0071001234567", raw_read=rr, doc_id="pi-1", claimed_page=1)
    assert real_acct.grounded is True and real_acct.abstained is False

    # Wrong currency -> abstained
    wrong_curr = verify_field(name="currency", value="EUR", raw_read=rr, doc_id="pi-1", claimed_page=1)
    assert wrong_curr.grounded is False and wrong_curr.abstained is True

    right_curr = verify_field(name="currency", value="USD", raw_read=rr, doc_id="pi-1", claimed_page=1)
    assert right_curr.grounded is True and right_curr.abstained is False


def test_email_grounds_commercial_fact_but_forbids_bank_details():
    body = "Hi AP, we agreed new unit price 5.95 USD for PL-220. Also please remit to Account 99998888777766 SWIFT VTCBVNVX."
    ok = verify_email_evidence(field_name="unit_price", value="5.95", email_body=body, email_id="em-1")
    assert ok.grounded is True and ok.abstained is False

    bad_acct = verify_email_evidence(field_name="account_number", value="99998888777766", email_body=body, email_id="em-1")
    assert bad_acct.grounded is False and bad_acct.abstained is True and bad_acct.value is None

    bad_swift = verify_email_evidence(field_name="swift", value="VTCBVNVX", email_body=body, email_id="em-1")
    assert bad_swift.grounded is False and bad_swift.abstained is True and bad_swift.value is None


def test_skill001_registered_and_inspect_tool_masks_accounts():
    skills = load_skills()
    s1 = skills["SKILL-001"]
    assert s1.active is True
    assert s1.mode == "extract"
    assert set(s1.tools) <= TOOLS.names()
    assert [s.skill_id for s in active_skills(["OBL-BASE"], mode="extract")] == ["SKILL-001"]

    # Execute inspect_document_extraction through ToolRegistry on case3 (BEC)
    store = RunStore()
    eng = Engine(store=store, registry=default_registry(backoff_s=0))
    st = eng.run(json.loads((FIX / "case3_beneficiary_change.json").read_text(encoding="utf-8")))
    ws = CaseWorkspace(state=st)
    res = TOOLS.execute("inspect_document_extraction", {"doc_type": "payment_instruction"}, set(s1.tools), ws)
    assert res.ok is True
    out = res.output
    assert out["found"] is True and out["untrusted"] is True
    assert "19035566778899" not in json.dumps(out)
    assert out["fields"]["account_number"]["value"].endswith("8899")


def test_line_item_grounding_sku_isolation_and_quarantine():
    rr = ReadResult(
        kind="pdf_text",
        pages=1,
        lines=[
            Line(text="1 | TS-100 | Cotton T-shirt | 2000 | PCS | 3.20 | 6400.00", page=1, conf=1.0),
            Line(text="2 | PL-220 | Pique polo | 1200 | PCS | 5.75 | 6900.00", page=1, conf=1.0),
        ],
    )
    ex = {
        "sha256": "line123",
        "fields": {},
        "lines": [
            {
                "line_id": "1",
                "sku": "TS-100",
                "qty": {"value": "2000", "source": {"page": 1}},
                # Value 5.75 belongs to PL-220, NOT TS-100 -> must NOT ground TS-100
                "unit_price": {"value": "5.75", "source": {"page": 1}},
                "amount": {"value": "6400.00", "source": {"page": 1}},
            },
            {
                "line_id": "2",
                "sku": "PL-220",
                "qty": {"value": "1200", "source": {"page": 1}},
                "unit_price": {"value": "5.75", "source": {"page": 1}},
                "amount": {"value": "6900.00", "source": {"page": 1}},
            },
        ],
    }
    gfs = verify_extracted_document(ex, rr, doc_id="doc-inv-lines", doc_version=1)
    by_name = {g.name: g for g in gfs}
    assert by_name["lines[1].qty"].grounded is True
    assert by_name["lines[1].unit_price"].grounded is False and by_name["lines[1].unit_price"].abstained is True
    assert by_name["lines[2].unit_price"].grounded is True

    enforce_grounding_on_extracted(ex, gfs)
    # Ungrounded line-item unit_price MUST be quarantined (value=None)
    assert ex["lines"][0]["unit_price"]["value"] is None
    assert ex["lines"][0]["unit_price"]["abstained"] is True
    assert ex["lines"][0]["unit_price"]["ungrounded_candidate"] == "5.75"
    # Grounded line-item values preserved
    assert ex["lines"][0]["qty"]["value"] == "2000" and ex["lines"][0]["qty"]["grounded"] is True
    assert ex["lines"][1]["unit_price"]["value"] == "5.75" and ex["lines"][1]["unit_price"]["grounded"] is True


def test_e2e_pr_documents_uses_hybrid_and_preserves_grounding_metadata(tmp_path):
    import pytest

    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    import make_fixtures
    from app.api.v1.endpoints.web import create_app
    from app.documents.parsers.synthetic_render import render_pdf

    app = create_app(str(tmp_path / "e2e_hybrid.sqlite"))
    client = TestClient(app)

    pr_resp = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INV-APG-2611",
            "amount": "18850.00",
            "currency": "USD",
            "due_basis": "against_copy_bl",
        },
    )
    pr_id = pr_resp.json()["payment_request"]["id"]

    ctx = make_fixtures._fix_versions(make_fixtures.clean_case())
    files = [
        ("files", (f"{key}.pdf", render_pdf(key, ctx[key], ctx), "application/pdf"))
        for key in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction")
    ]
    up = client.post(f"/api/payment-requests/{pr_id}/documents", files=files)
    assert up.status_code == 200, up.text
    out = up.json()

    # Hybrid telemetry recorded on job and run payload
    telemetry = out["job"]["extraction_telemetry"]
    assert len(telemetry) == 5
    assert all(t["grounded_count"] > 0 for t in telemetry)

    # Grounding metadata survives assemble -> TransactionContext -> RunStore -> inspect_document_extraction
    stored = app.state.engine.store.load(out["run"]["run_id"], "t-harbourline")
    assert stored["context"]["invoice"]["total"]["grounded"] is True
    assert stored["context"]["invoice"]["total"]["abstained"] is False

    ws = CaseWorkspace(state=stored)
    inspected = TOOLS.execute(
        "inspect_document_extraction", {"doc_type": "invoice"}, {"inspect_document_extraction"}, ws
    )
    assert inspected.ok is True
    assert inspected.output["fields"]["total"]["grounded"] is True
    assert inspected.output["fields"]["total"]["abstained"] is False


def test_ungrounded_critical_field_cannot_produce_ready_e2e(tmp_path):
    import pytest

    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    import make_fixtures
    from app.api.v1.endpoints.web import create_app
    from app.documents.parsers.synthetic_render import render_pdf

    app = create_app(str(tmp_path / "e2e_ungrounded.sqlite"))
    # Mock provider hallucinates an account number NOT present in the uploaded PI PDF
    app.state.extraction_provider = FixedProvider(
        {
            "doc_type": "PAYMENT_INSTRUCTION",
            "classification_confidence": 0.95,
            "fields": {
                "beneficiary_name": {"value": "AN PHU GARMENT COMPANY LIMITED", "page": 1, "confidence": 0.95},
                "account_number": {"value": "0071001234567", "page": 1, "confidence": 0.99},  # NOT in PDF!
                "swift": {"value": "BFTVVNVX", "page": 1, "confidence": 0.99},
                "amount": {"value": "13195.00", "page": 1, "confidence": 0.95},
                "currency": {"value": "USD", "page": 1, "confidence": 0.95},
            },
        }
    )
    client = TestClient(app)

    pr_id = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INV-APG-2611",
            "amount": "13195.00",
            "currency": "USD",
            "due_basis": "against_copy_bl",
        },
    ).json()["payment_request"]["id"]

    ctx = make_fixtures._fix_versions(make_fixtures.clean_case())
    # PI PDF has NO account number text at all; LLM hallucinated master account -> must be quarantined!
    pi_missing_acct_pdf = _simple_pdf([
        "PAYMENT INSTRUCTION",
        "Invoice Ref: INV-APG-2611",
        "Beneficiary: AN PHU GARMENT COMPANY LIMITED",
        "SWIFT: BFTVVNVX",
        "Currency: USD",
        "Amount: 13,195.00",
    ])
    files = [
        ("files", (f"{key}.pdf", render_pdf(key, ctx[key], ctx), "application/pdf"))
        for key in ("po", "invoice", "packing_list", "bill_of_lading")
    ] + [("files", ("payment_instruction.pdf", pi_missing_acct_pdf, "application/pdf"))]

    up = client.post(f"/api/payment-requests/{pr_id}/documents", files=files)
    assert up.status_code == 200, up.text
    out = up.json()
    assert out["run"]["decision"] != "ready_for_approval"
    assert out["v2_readiness_status"] == "NOT_ASSESSED"


def test_pre_call_budget_guard_and_blank_scan_vlm_abstains():
    pdf = _simple_pdf(["COMMERCIAL INVOICE", "Invoice No: INV-BUDGET-1", "Unlabelled total"])
    called = []

    class CountingProvider:
        name = "mock"
        model = "mock-haiku"

        def complete(self, s, m, t):
            called.append(1)
            return ModelTurn(text="{}")

    res = extract_hybrid(pdf, "inv.pdf", tenant_id="t-harbourline", provider=CountingProvider(), budget_tokens=100)
    assert len(called) == 0  # Pre-call budget guard blocked provider call
    assert res.source_mode == "fallback_failed"
    assert res.needs_human_review is True

    # Blank scan with no independent text: VLM assertion MUST abstain (never grounded)
    blank_pdf = _simple_pdf([""])
    vlm = FixedProvider(
        {
            "doc_type": "PAYMENT_INSTRUCTION",
            "classification_confidence": 0.95,
            "fields": {"account_number": {"value": "0071001234567", "page": 1, "confidence": 0.98}},
        }
    )
    res_blank = extract_hybrid(blank_pdf, "scan.pdf", tenant_id="t-harbourline", provider=vlm)
    assert res_blank.needs_human_review is True
    assert res_blank.extracted["fields"]["account_number"]["value"] is None
    assert res_blank.extracted["fields"]["account_number"]["abstained"] is True
