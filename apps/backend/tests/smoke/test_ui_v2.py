"""Review UI V2 smoke tests (AC-08, AC-13, AC-14, AC-15)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.api.v1.endpoints.web import create_app  # noqa: E402
from app.domain.trust_boundary import strip_server_fields_for_client  # noqa: E402

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"
STATIC_FILES = (
    "index.html",
    "styles.css",
    "i18n.js",
    "api.js",
    "dashboard.js",
    "detail.js",
    "app.js",
    "payment.js",
)


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(str(tmp_path / "ui_v2.sqlite")))


# ---------------------------------------------------------------------------
# AC-13: Dashboard UI V2 static bundle, TradeGuard AI product and NovaCore team, no CDN, separated statuses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-13"])
def test_static_assets_served_with_novacore_brand_and_no_cdn(_ac, client):
    contents: dict[str, str] = {}
    for name in STATIC_FILES:
        resp = client.get(f"/{name}")
        assert resp.status_code == 200, f"Static file /{name} must be served (got {resp.status_code})"
        contents[name] = resp.text

    html = contents["index.html"]
    assert "<title>TradeGuard AI" in html
    brand = re.search(r'<a class="brand"[^>]*>(.*?)</a>', html, re.S)
    assert brand and re.sub(r"<[^>]+>", "", brand.group(1)).strip() == "TradeGuard AI"
    assert "Nhóm NovaCore" in html
    for credit in ("Nhóm NovaCore", "Team NovaCore"):
        assert f"TradeGuard AI · {credit}" in contents["i18n.js"]
    assert '<script src="payment.js">' in html

    # No external CDN dependencies in HTML or CSS
    for name in ("index.html", "styles.css"):
        body = contents[name]
        assert not re.search(r"https?://", body, re.IGNORECASE), f"External URL/CDN found in {name}"

    # Default language vi, topbar controls, modular script tags
    html = contents["index.html"]
    assert 'lang="vi"' in html
    assert 'id="roleSelect"' in html
    assert 'id="reviewerInput"' in html
    assert 'id="themeToggle"' in html
    assert 'id="langToggle"' in html
    assert "prefers-color-scheme: dark" in html
    assert "prefers-color-scheme: dark" in contents["app.js"]
    assert client.get("/logo.png").status_code == 200
    for script_name in ("i18n.js", "api.js", "dashboard.js", "detail.js", "app.js"):
        assert f'src="{script_name}"' in html

    # Uses .notice instead of .banner / .alert
    css = contents["styles.css"]
    assert ".notice" in css
    assert ".banner" not in css
    assert ".alert" not in css

    # Dashboard renders 3 separated status columns and supports empty/loading/error states
    dash_js = contents["dashboard.js"]
    assert "readiness_status" in dash_js
    assert "execution_status" in dash_js
    assert "approval_status" in dash_js
    assert "/api/batches" in dash_js or "/api/batches" in contents["api.js"]
    assert "/api/demo/seed" in dash_js


@pytest.mark.parametrize("_ac", ["AC-13"])
def test_dashboard_apis_return_v2_config_and_separated_statuses(_ac, client):
    cfg = client.get("/api/config/ui")
    assert cfg.status_code == 200
    cfg_data = cfg.json()
    assert cfg_data["auth_mode"] == "demo"
    assert set(cfg_data["roles"].keys()) >= {"ap", "finance_manager", "cfo", "controller"}
    assert "single_approval_limit_usd" in cfg_data

    # Seed demo cases via API and verify separated status columns exist
    seed = client.post("/api/demo/seed")
    assert seed.status_code == 200
    txs = client.get("/api/transactions", headers={"X-Role": "finance_manager"}).json()
    assert len(txs) >= 1
    for tx in txs:
        assert tx["readiness_status"] in {"READY", "NEEDS_REVIEW", "BLOCKED", "NOT_ASSESSED"}
        assert tx["execution_status"] in {"completed", "running", "failed", "rejected", "superseded"}
        assert tx["approval_status"]
        assert "requires_two_level" in tx
        assert "snapshot_changed" in tx
        assert isinstance(tx.get("is_v2"), bool)


# ---------------------------------------------------------------------------
# AC-14: Detail UI V2 (3 badges, harness monitor, 2-level approval, copy-only draft)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-14"])
def test_detail_ui_bundle_and_harness_api_contract(_ac, client):
    detail_js = client.get("/detail.js").text
    assert "/harness" in detail_js
    assert "/confirm-trusted-data" in detail_js
    assert "/feedback" in detail_js
    assert "snapshot_changed" in detail_js
    assert "context_hash" in detail_js
    assert "readiness_status" in detail_js
    assert "execution_status" in detail_js
    assert "approval_status" in detail_js

    # Strictly no auto-send email capability in UI
    lowered = detail_js.lower()
    assert "mailto:" not in lowered
    assert "/send-email" not in lowered
    assert "send_external_email" not in lowered
    assert "clipboard" in lowered

    # Real backend detail + harness endpoints return required fields
    p = strip_server_fields_for_client(json.loads((FIX / "case3_beneficiary_change.json").read_text(encoding="utf-8")))
    rid = client.post("/api/runs/json", json=p).json()["run_id"]

    detail_resp = client.get(f"/api/runs/{rid}", headers={"X-Role": "finance_manager"})
    assert detail_resp.status_code == 200
    d = detail_resp.json()
    assert d["readiness_status"] == "BLOCKED"
    assert d["execution_status"] == "completed"
    assert d["approval_status"] == "pending"
    assert d["context_hash"]
    assert d["approval"]["can_approve"] is False
    assert d["approval"]["block_reason"] in {"blocked", "critical_finding_open"}

    harness_resp = client.get(f"/api/runs/{rid}/harness", headers={"X-Role": "finance_manager"})
    assert harness_resp.status_code == 200
    h = harness_resp.json()
    assert "budget" in h and "limits" in h["budget"] and "used" in h["budget"]
    assert "blocked_calls" in h
    assert "guardrail_alerts" in h
    assert isinstance(h["harness_audit"], list)


# ---------------------------------------------------------------------------
# AC-08: Redaction on UI APIs + XSS escaping helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-08"])
def test_ui_apis_redact_accounts_and_frontend_escapes_html(_ac, client):
    p = strip_server_fields_for_client(json.loads((FIX / "case3_beneficiary_change.json").read_text(encoding="utf-8")))
    rid = client.post("/api/runs/json", json=p).json()["run_id"]

    cfg_text = json.dumps(client.get("/api/config/ui").json())
    txs_text = json.dumps(client.get("/api/transactions").json())
    detail_text = json.dumps(client.get(f"/api/runs/{rid}").json())
    harness_text = json.dumps(client.get(f"/api/runs/{rid}/harness").json())
    combined = cfg_text + txs_text + detail_text + harness_text

    for raw_acct in ("0071001234567", "19035566778899", "1903 5566 7788 99", "0071 0012 3456 7"):
        assert raw_acct not in combined
    assert "****8899" in detail_text

    # Frontend API module exposes esc() and uses it for XSS defense
    api_js = client.get("/api.js").text
    assert "function esc(" in api_js or "esc =" in api_js
    assert "X-Role" in api_js
    assert "X-Principal-Type" in api_js


# ---------------------------------------------------------------------------
# AC-15: V1 compatibility hooks preserved for Playwright XSS test
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-15"])
def test_v1_playwright_safety_selectors_preserved(_ac, client):
    dash_js = client.get("/dashboard.js").text
    detail_js = client.get("/detail.js").text

    # test_safety.py expects table.tx, #viewer .paper, and .doc-tabs button
    assert "table class=\"tx-table tx\"" in dash_js or "table class=\"tx" in dash_js
    assert 'id="viewer"' in detail_js
    assert 'class="paper' in detail_js
    assert 'class="doc-tabs"' in detail_js


def test_s2_c_dashboard_v2_entry_and_payment_ux_strings(client):
    dash_js = client.get("/dashboard.js").text
    i18n_js = client.get("/i18n.js").text
    pay_js = client.get("/payment.js").text

    # Dashboard surfaces Payment Request V2 entry and clearly marks legacy V1 upload
    assert "#/payment" in dash_js
    assert "newPaymentV2Btn" in dash_js
    assert "V1 cũ" in i18n_js
    assert "Legacy V1" in i18n_js

    # payment.js translates technical codes, labels fallback mode, renders tasks/blocking/next action, keeps JSON in details
    for token in (
        "VERDICT_VI",
        "OBLIGATION_VI",
        "STALE_VI",
        "AGENT_MODE_VI",
        "Chế độ dự phòng",
        "fallback_used",
        "template_fallback_tasks",
        "Lý do đang chặn",
        "Bước tiếp theo",
        "Người xử lý",
        "Bằng chứng",
        "Agent đề xuất",
        "Mẫu dự phòng",
        "Nghĩa vụ S4",
        "Dữ liệu kỹ thuật (JSON)",
        "esc(",
    ):
        assert token in pay_js, f"Missing expected S2-C UI token in payment.js: {token}"
