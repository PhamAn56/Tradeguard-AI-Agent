"""R27-03 — Playwright Chromium Browser Test for English & Vietnamese Demo Journey.

Switches to English (EN), navigates through the V2 Payment Request creation form
and all 4 demo cases (Clean, PO Mismatch, Beneficiary Change, Missing B/L),
verifies critical English interface headings/labels render without stray Vietnamese
template headings, and verifies switching back to Vietnamese (VI) still works.
"""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.api.v1.endpoints.web import create_app  # noqa: E402
from tests.smoke.test_safety import _launch_chromium, _load_playwright_sync_api  # noqa: E402

PDF_FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic" / "pdf"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_server(app) -> tuple[str, uvicorn.Server, threading.Thread]:
    port = _free_port()
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    srv = uvicorn.Server(cfg)
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.1)
    return f"http://127.0.0.1:{port}", srv, th


def _seed_v2_case(client: TestClient, supplier_id: str, invoice_ref: str, amount: str, pdfs: list[Path]) -> str:
    headers = {"X-Role": "controller"}
    r_pr = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": supplier_id,
            "invoice_ref": invoice_ref,
            "amount": amount,
            "currency": "USD",
            "due_basis": "balance_after_bl",
        },
        headers=headers,
    )
    assert r_pr.status_code in (200, 201), r_pr.text
    pr_id = r_pr.json()["payment_request"]["id"]

    files = [("files", (p.name, p.read_bytes(), "application/pdf")) for p in pdfs]
    r_doc = client.post(
        f"/api/payment-requests/{pr_id}/documents",
        files=files,
        headers=headers,
    )
    assert r_doc.status_code in (200, 201), r_doc.text
    rid = r_doc.json()["run"]["run_id"]

    r_eval = client.post(
        f"/api/runs/{rid}/evaluate",
        json={"variant": "v1_75"},
        headers=headers,
    )
    assert r_eval.status_code == 200, r_eval.text
    return rid


def test_r27_03_english_and_vietnamese_demo_journey_in_chromium(tmp_path):
    playwright = _load_playwright_sync_api()
    app = create_app(str(tmp_path / "ui_en.sqlite"))
    client = TestClient(app)

    # Seed all 4 real V2 demo cases
    case1_pdfs = sorted((PDF_FIX / "case1_clean").glob("*.pdf"))
    case2_pdfs = sorted((PDF_FIX / "case2_mismatch").glob("*.pdf"))
    case3_pdfs = sorted((PDF_FIX / "case3_beneficiary_change").glob("*.pdf"))
    case4_pdfs = [p for p in case1_pdfs if "bl" not in p.name.lower() and "bol" not in p.name.lower()]

    run_ids = [
        _seed_v2_case(client, "SUP-VN-ANPHU", "INV-APG-2611", "13195.00", case1_pdfs),
        _seed_v2_case(client, "SUP-VN-ANPHU", "INV-APG-2612", "13945.00", case2_pdfs),
        _seed_v2_case(client, "SUP-VN-ANPHU", "INV-APG-2613", "13195.00", case3_pdfs),
        _seed_v2_case(client, "SUP-VN-ANPHU", "INV-APG-2614", "13195.00", case4_pdfs),
    ]

    url, srv, th = _start_server(app)
    try:
        with playwright.sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_default_timeout(10_000)
            console_errors: list[str] = []
            page.on("pageerror", lambda err: console_errors.append(str(err)))

            # 1. Open app & switch to English
            page.goto(url, wait_until="networkidle")
            page.evaluate("window.NC_I18N.setLang('en')")

            # 2. Check V2 Payment Request creation form in English
            page.goto(f"{url}/?en0#/payment", wait_until="networkidle")
            page.wait_for_selector("section.payment-workspace h1")
            form_text = page.locator("section.payment-workspace").inner_text()
            assert "Payment Request V2" in form_text
            assert "Create Request & Upload Documents" in form_text
            assert "Yêu cầu thanh toán V2" not in form_text

            # 3. Walk through all 4 demo cases in English mode
            for idx, rid in enumerate(run_ids, start=1):
                page.goto(f"{url}/?en{idx}#/payment/{rid}", wait_until="networkidle")
                page.wait_for_selector("article.pay-summary-card")
                body = page.locator("section.payment-workspace").inner_text()
                assert "Payment Verification V2" in body, f"Case {idx} missing EN title"
                assert "Six-Obligation Ledger" in body, f"Case {idx} missing EN ledger heading"
                assert "Agent Investigation" in body, f"Case {idx} missing EN agent heading"
                assert "Kiểm tra thanh toán V2" not in body, f"Case {idx} leaked VI title"
                assert "Nghĩa vụ kiểm tra" not in body, f"Case {idx} leaked VI ledger heading"

            # 4. Switch back to Vietnamese and confirm VI mode still works
            page.evaluate("window.NC_I18N.setLang('vi')")
            page.goto(f"{url}/?vi1#/payment/{run_ids[0]}", wait_until="networkidle")
            page.wait_for_selector("article.pay-summary-card")
            vi_body = page.locator("section.payment-workspace").inner_text()
            assert "Kiểm tra thanh toán V2" in vi_body
            assert "Nghĩa vụ kiểm tra" in vi_body

            browser.close()
            assert console_errors == []
    finally:
        srv.should_exit = True
        th.join(timeout=5)


def test_missing_bill_of_lading_names_unrun_checks_instead_of_blank_findings(tmp_path):
    """Demo case 4 on a clean DB: rules that could not run have no message, so the UI must name them itself.

    Own DB on purpose: a dossier for an invoice that is already stored reuses its earlier bill of lading."""
    playwright = _load_playwright_sync_api()
    app = create_app(str(tmp_path / "ui_missing_bl.sqlite"))
    pdfs = [p for p in sorted((PDF_FIX / "case1_clean").glob("*.pdf")) if "bill_of_lading" not in p.name]
    assert len(pdfs) == 4
    rid = _seed_v2_case(TestClient(app), "SUP-VN-ANPHU", "INV-APG-2611", "13195.00", pdfs)
    rules = "RULE-012, RULE-013, RULE-015, RULE-019"

    url, srv, th = _start_server(app)
    try:
        with playwright.sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_default_timeout(10_000)
            page.goto(url, wait_until="networkidle")
            for lang, expected in (("en", f"4 checks not run yet: {rules}"), ("vi", f"4 kiểm tra chưa chạy được: {rules}")):
                page.evaluate("(l) => window.NC_I18N.setLang(l)", lang)
                page.goto(f"{url}/?{lang}#/payment/{rid}", wait_until="networkidle")
                page.wait_for_selector("article.pay-summary-card")
                bullets = [t.strip() for t in page.locator(".pay-obl-open li").all_inner_texts()]
                assert "" not in bullets
                assert expected in bullets
                assert any("BILL_OF_LADING" in t for t in bullets)  # the actual cause stays visible
                assert expected in page.locator(".pay-block-box").inner_text()
            browser.close()
    finally:
        srv.should_exit = True
        th.join(timeout=5)
