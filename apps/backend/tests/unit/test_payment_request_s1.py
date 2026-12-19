"""S1-01 & S1-03 Tests: Shared Contracts, Payment Request, Server Context Builder & Persistence."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import make_fixtures  # noqa: E402
from app.api.v1.endpoints.web import create_app  # noqa: E402
from app.documents.parsers.synthetic_render import render_pdf  # noqa: E402
from app.domain.payment_request import PaymentRequestService  # noqa: E402
from app.repositories.store import RunStore  # noqa: E402
from app.schemas.v2_contracts import (  # noqa: E402
    GroundedField,
    ObligationId,
    ObligationRecord,
    ObligationStatus,
    PaymentHistoryEntry,
    PaymentHistoryStatus,
    PaymentRequestCreate,
    SkillResult,
    SkillStatus,
    TraceEvent,
    TrustLevel,
)


@pytest.fixture
def app_and_client(tmp_path):
    app = create_app(str(tmp_path / "pr.sqlite"))
    return app, TestClient(app)


def _clean_pdf_files():
    ctx = make_fixtures._fix_versions(make_fixtures.clean_case())
    return [
        ("files", (f"{key}.pdf", render_pdf(key, ctx[key], ctx), "application/pdf"))
        for key in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction")
    ]


# --------------------------------------------------------------------------- #
# S1-01: Shared V2 Contracts (BRD §25.1)
# --------------------------------------------------------------------------- #
def test_v2_shared_contracts_decimal_and_missing_none():
    gf = GroundedField(name="account_number", value=None, doc_id="D1", page=1, grounded=False, abstained=True)
    assert gf.value is None and gf.trust_level == TrustLevel.UNTRUSTED

    obl = ObligationRecord(
        id=ObligationId.OBL_AMT,
        status=ObligationStatus.FAILED,
        rule_results=["RULE-025"],
        rule_version="v2",
        policy_version="p1",
    )
    assert obl.id == ObligationId.OBL_AMT and obl.waiver_id is None

    sr = SkillResult(skill_id="SKILL-003", version="1", status=SkillStatus.NEEDS_INPUT, reason="awaiting merchandiser")
    assert sr.proposed_facts == []

    te = TraceEvent(run_id="R1", step=1, skill_id="SKILL-003", tool="read_email", allowed=True, ms=420, tokens_in=1000)
    assert te.tokens_out is None


def test_payment_request_create_rejects_server_fields(app_and_client):
    _, client = app_and_client
    r = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INV-APG-2611",
            "amount": "9310.00",
            "currency": "USD",
            "due_basis": "against_copy_bl",
            "beneficiary_ref": "spoofed",
            "created_by": "attacker",
        },
    )
    assert r.status_code == 422
    assert r.json()["code"] == "trusted_boundary_violation"


# --------------------------------------------------------------------------- #
# S1-03: Idempotency (same vs different payload), Tenant Isolation & Precision
# --------------------------------------------------------------------------- #
def test_payment_request_create_idempotency_conflict_and_tenant_isolation(app_and_client):
    _, client = app_and_client
    body = {
        "supplier_id": "SUP-VN-ANPHU",
        "invoice_ref": "INV-APG-2611",
        "amount": "1234567890.123456",
        "currency": "usd",
        "due_basis": "against_copy_bl",
        "idempotency_key": "idem-001",
    }
    r1 = client.post("/api/payment-requests", json=body, headers={"X-Actor-Id": "ap.lin"})
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["deduplicated"] is False
    assert d1["v2_readiness_status"] == "NOT_ASSESSED"
    pr = d1["payment_request"]
    assert pr["amount"] == "1234567890.123456" and pr["currency"] == "USD"
    assert pr["created_by"] == "ap.lin"
    assert pr["beneficiary_ref"] == "master:t-harbourline:SUP-VN-ANPHU"
    assert d1["server_context"]["stale"] is False
    assert d1["server_context"]["payment_history"]["status"] == "UNKNOWN"

    # Idempotent repeat with SAME payload -> deduplicated=True
    r2 = client.post("/api/payment-requests", json=body)
    assert r2.status_code == 200
    assert r2.json()["deduplicated"] is True
    assert r2.json()["payment_request"]["id"] == pr["id"]

    # Same idempotency_key with DIFFERENT payload -> HTTP 409 conflict
    different = {**body, "amount": "9999.00"}
    r_conflict = client.post("/api/payment-requests", json=different)
    assert r_conflict.status_code == 409
    assert r_conflict.json()["code"] == "idempotency_conflict"

    # Tenant isolation: another tenant gets 404 on GET and POST /documents
    assert client.get(f"/api/payment-requests/{pr['id']}", headers={"X-Tenant-Id": "t-other"}).status_code == 404
    assert (
        client.post(
            f"/api/payment-requests/{pr['id']}/documents",
            files=_clean_pdf_files(),
            headers={"X-Tenant-Id": "t-other"},
        ).status_code
        == 404
    )
    assert client.get("/api/payment-requests", headers={"X-Tenant-Id": "t-other"}).json() == []

    # Same idempotency key on another tenant creates an isolated PR
    r_other = client.post("/api/payment-requests", json=body, headers={"X-Tenant-Id": "t-other"})
    assert r_other.status_code == 200
    assert r_other.json()["deduplicated"] is False
    assert r_other.json()["payment_request"]["id"] != pr["id"]


# --------------------------------------------------------------------------- #
# S1-03: Payment Request passed into verification context & alignment checks
# --------------------------------------------------------------------------- #
def test_payment_request_passed_into_run_context_and_never_v2_ready_without_s4(app_and_client):
    app, client = app_and_client
    r = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INV-APG-2611",
            "amount": "13300.00",
            "currency": "USD",
            "due_basis": "against_copy_bl",
        },
    )
    pr_id = r.json()["payment_request"]["id"]

    up = client.post(f"/api/payment-requests/{pr_id}/documents", files=_clean_pdf_files())
    assert up.status_code == 200, up.text
    out = up.json()
    assert out["run"]["decision"] == "ready_for_approval"  # V1 engine result
    assert out["v2_readiness_status"] == "NOT_ASSESSED"  # V2 READY requires S4 Policy Gate
    assert out["server_context"]["v2_readiness_status"] == "NOT_ASSESSED"
    assert out["job"]["job_id"] in out["payment_request"]["linked_batch_ids"]
    assert out["run"]["run_id"] in out["payment_request"]["linked_run_ids"]

    # Verify PaymentRequest & ServerContext were injected INTO the run payload before engine.run()
    stored_run = app.state.engine.store.load(out["run"]["run_id"], "t-harbourline")
    assert stored_run["payload"]["_payment_request"]["id"] == pr_id
    assert stored_run["payload"]["_server_context"]["payment_request_id"] == pr_id

    # Verify S3 gate_bridge does NOT promote V1 ready_for_approval to V2 READY when V2 PR obligations are pending
    from app.agents.runtime.gate_bridge import gate_of, obligations_view

    assert gate_of(stored_run) == "NOT_ASSESSED"
    obl_view = obligations_view(stored_run)
    assert obl_view["gate"] == "NOT_ASSESSED"
    assert obl_view["obligations"]["OBL-PR"]["status"] == "PENDING"
    assert obl_view["obligations"]["OBL-AMT"]["status"] == "PENDING"

    # Payment history is still UNKNOWN -> flagged in alignment mismatches
    align = out["server_context"]["pr_alignment"]
    assert align["payment_history_status"] == "UNKNOWN"
    assert "payment_history_unknown" in align["mismatches"]


def test_payment_request_amount_and_supplier_mismatch_flagged(app_and_client):
    _, client = app_and_client
    r = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": "SUP-VN-SONGHONG",  # does NOT match AN PHU in clean docs
            "invoice_ref": "INV-APG-2611",
            "amount": "99999.99",  # does NOT match invoice total
            "currency": "USD",
            "due_basis": "against_copy_bl",
        },
    )
    pr_id = r.json()["payment_request"]["id"]

    up = client.post(f"/api/payment-requests/{pr_id}/documents", files=_clean_pdf_files())
    assert up.status_code == 200, up.text
    out = up.json()
    # Even if V1 documents are internally clean, V2 readiness is NOT_ASSESSED and mismatches are surfaced
    assert out["v2_readiness_status"] == "NOT_ASSESSED"
    align = out["server_context"]["pr_alignment"]
    assert align["amount_matches_invoice"] is False
    assert align["supplier_matches"] is False
    assert "pr_amount_mismatch" in align["mismatches"]
    assert "pr_supplier_mismatch" in align["mismatches"]
    assert "payment_history_unknown" in align["mismatches"]


# --------------------------------------------------------------------------- #
# S1-03: Payment History scoped by (tenant, supplier, invoice, currency) & Stale
# --------------------------------------------------------------------------- #
def test_payment_history_scoping_tri_state_and_stale_invalidation(app_and_client):
    app, client = app_and_client
    pr_svc: PaymentRequestService = app.state.pr_service

    # 1. Default: UNKNOWN (total_paid_amount is None, NOT 0)
    h0 = pr_svc.get_payment_history("t-harbourline", "SUP-VN-ANPHU", "INV-TRI-01", "USD")
    assert h0.status == PaymentHistoryStatus.UNKNOWN
    assert h0.total_paid_amount is None

    r = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INV-TRI-01",
            "amount": "5000.00",
            "currency": "USD",
            "due_basis": "against_copy_bl",
        },
    )
    pr_id = r.json()["payment_request"]["id"]
    assert r.json()["server_context"]["stale"] is False

    # 2. Confirm CONFIRMED_NONE for (t-harbourline, SUP-VN-ANPHU, INV-TRI-01, USD)
    h1 = pr_svc.confirm_no_prior_payments(
        "t-harbourline", "SUP-VN-ANPHU", "INV-TRI-01", "USD", confirmed_by="controller@harbourline.hk"
    )
    assert h1.status == PaymentHistoryStatus.CONFIRMED_NONE
    assert h1.total_paid_amount == Decimal("0")

    # Different supplier or different currency or different tenant MUST remain UNKNOWN
    assert pr_svc.get_payment_history("t-harbourline", "SUP-VN-SONGHONG", "INV-TRI-01", "USD").status == PaymentHistoryStatus.UNKNOWN
    assert pr_svc.get_payment_history("t-harbourline", "SUP-VN-ANPHU", "INV-TRI-01", "HKD").status == PaymentHistoryStatus.UNKNOWN
    assert pr_svc.get_payment_history("t-other", "SUP-VN-ANPHU", "INV-TRI-01", "USD").status == PaymentHistoryStatus.UNKNOWN

    # Live GET detects stale context because payment history changed
    detail = client.get(f"/api/payment-requests/{pr_id}").json()
    assert detail["server_context"]["stale"] is True
    assert "payment_history_changed" in detail["server_context"]["stale_reasons"]
    assert detail["server_context"]["payment_history"]["status"] == "CONFIRMED_NONE"

    # 3. Record deposit -> RECORDED with exact Decimal precision
    entry = PaymentHistoryEntry(
        entry_id="PAY-DEP-01",
        supplier_id="SUP-VN-ANPHU",
        invoice_ref="INV-TRI-01",
        amount=Decimal("1500.005"),
        currency="USD",
        kind="deposit",
        source="bank_statement_csv",
        confirmed_by="controller@harbourline.hk",
        confirmed_at=datetime.now(timezone.utc),
    )
    h2 = pr_svc.record_payment_history_entry("t-harbourline", entry)
    assert h2.status == PaymentHistoryStatus.RECORDED
    assert h2.total_paid_amount == Decimal("1500.005")

    # Cannot downgrade RECORDED back to CONFIRMED_NONE
    with pytest.raises(ValueError):
        pr_svc.confirm_no_prior_payments(
            "t-harbourline", "SUP-VN-ANPHU", "INV-TRI-01", "USD", confirmed_by="controller@harbourline.hk"
        )


def test_stale_context_detects_documents_master_and_policy_changes(tmp_path):
    master_dir = tmp_path / "master"
    master_dir.mkdir()
    master_file = master_dir / "t-stale.json"
    master_data = {
        "tenant_id": "t-stale",
        "suppliers": [
            {
                "supplier_id": "SUP-1",
                "names": ["Supplier One"],
                "verified_beneficiary": {
                    "supplier_id": "SUP-1",
                    "beneficiary_name": "Supplier One",
                    "account_number": "111122223333",
                },
            }
        ],
        "approved_pos": [],
        "beneficiary_changes": [],
        "config": {"amount_abs_tolerance": "0.01"},
    }
    master_file.write_text(json.dumps(master_data), encoding="utf-8")

    store = RunStore(str(tmp_path / "stale.sqlite"))
    svc = PaymentRequestService(store, master_dir=master_dir)
    pr, meta0, _ = svc.create(
        "t-stale",
        PaymentRequestCreate(
            supplier_id="SUP-1",
            invoice_ref="INV-S1",
            amount=Decimal("1000.00"),
            currency="USD",
            due_basis="against_copy_bl",
        ),
        created_by="ap.test",
    )
    assert meta0.stale is False

    # Link initial documents snapshot
    doc_v1 = {"invoice": {"invoice_number": {"value": "INV-S1"}, "total": {"value": "1000.00"}}}
    from app.domain.context_builder import compute_documents_hash

    pr = svc.link_batch("t-stale", pr.id, job_id="job_1", documents_hash=compute_documents_hash(doc_v1))

    # Mutate documents, master account, and policy tolerance
    doc_v2 = {"invoice": {"invoice_number": {"value": "INV-S1"}, "total": {"value": "1200.00"}}}
    master_data["suppliers"][0]["verified_beneficiary"]["account_number"] = "444455556666"
    master_data["config"]["amount_abs_tolerance"] = "0.05"
    master_file.write_text(json.dumps(master_data), encoding="utf-8")

    meta1 = svc.context_builder.inspect_payment_request_context("t-stale", pr, run_context=doc_v2)
    assert meta1.stale is True
    assert set(meta1.stale_reasons) == {"documents_changed", "master_changed", "policy_changed"}


def test_s4_unified_find_payment_requests_normalized_and_migrated(tmp_path):
    """Unified RunStore.find_payment_requests supports S4 OBL-AMT/RULE-036 normalized invoice lookup."""
    import sqlite3

    db_path = tmp_path / "legacy_pr.sqlite"
    # Simulate an existing DB created before invoice_ref_norm existed (non-destructive migration)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """CREATE TABLE payment_requests (
            pr_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, idempotency_key TEXT,
            transaction_id TEXT, supplier_id TEXT NOT NULL, invoice_ref TEXT NOT NULL,
            amount TEXT NOT NULL, currency TEXT NOT NULL, due_basis TEXT NOT NULL,
            detail_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )"""
    )
    conn.commit()
    conn.close()

    store = RunStore(str(db_path))
    try:
        svc = PaymentRequestService(store)
        pr1, _, _ = svc.create(
            "t-harbourline",
            PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INV-2026/0042",
                amount=Decimal("4500.50"),
                currency="USD",
                due_basis="deposit",
            ),
            created_by="ap.one",
        )
        pr2, _, _ = svc.create(
            "t-harbourline",
            PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="inv 2026-0042",
                amount=Decimal("5500.00"),
                currency="USD",
                due_basis="balance",
            ),
            created_by="ap.two",
        )
        # Different tenant must be isolated
        svc.create(
            "t-other",
            PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INV-2026-0042",
                amount=Decimal("1000.00"),
                currency="USD",
                due_basis="balance",
            ),
            created_by="ap.other",
        )

        found = store.find_payment_requests("t-harbourline", "SUP-VN-ANPHU", "INV20260042")
        assert [r["id"] for r in found] == [pr1.id, pr2.id]
        assert Decimal(str(found[0]["amount"])) == Decimal("4500.50")
    finally:
        store._db.close()


# --------------------------------------------------------------------------- #
# PostgreSQL integration test (aligned with backend-ci.yml TG_PG_URL)
# --------------------------------------------------------------------------- #
def test_payment_request_postgres_persistence():
    pg_base = os.environ.get("TG_PG_URL") or os.environ.get("TG_TEST_POSTGRES_URL")
    if not pg_base:
        pytest.skip("set TG_PG_URL to run PostgreSQL tests")
    import psycopg

    db_name = "tg_s1_" + uuid.uuid4().hex[:8]
    with psycopg.connect(pg_base, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {db_name}")
    pg_url = f"{pg_base.rsplit('/', 1)[0]}/{db_name}"
    try:
        store = RunStore(pg_url)
        svc = PaymentRequestService(store)
        pr, _, _ = svc.create(
            "t-harbourline",
            PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INV-PG-01",
                amount=Decimal("2500.123456"),
                currency="USD",
                due_basis="against_copy_bl",
                idempotency_key="pg-idem-01",
            ),
            created_by="ci.pg",
        )
        loaded = svc.get("t-harbourline", pr.id)
        assert loaded is not None and loaded.amount == Decimal("2500.123456")
        h = svc.confirm_no_prior_payments("t-harbourline", "SUP-VN-ANPHU", "INV-PG-01", "USD", confirmed_by="ci.pg")
        assert h.status == PaymentHistoryStatus.CONFIRMED_NONE
    finally:
        with psycopg.connect(pg_base, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE)")
