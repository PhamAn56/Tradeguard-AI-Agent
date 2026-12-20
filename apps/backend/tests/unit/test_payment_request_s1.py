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
from app.domain.payment_request import IdempotencyConflictError, PaymentRequestService  # noqa: E402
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


def test_legacy_db_backfills_invoice_ref_norm_and_preserves_missing_history_source(tmp_path):
    """Pre-populated legacy SQLite DB: backfills invoice_ref_norm (INV-APG/26/11 -> INVAPG2611)
    and keeps legacy payment_history.source=None (missing provenance, never fabricated)."""
    import sqlite3

    db_path = tmp_path / "prepopulated_legacy.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """CREATE TABLE payment_requests (
            pr_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, idempotency_key TEXT,
            transaction_id TEXT, supplier_id TEXT NOT NULL, invoice_ref TEXT NOT NULL,
            amount TEXT NOT NULL, currency TEXT NOT NULL, due_basis TEXT NOT NULL,
            detail_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE payment_history (
            tenant_id TEXT NOT NULL, supplier_id TEXT NOT NULL, invoice_ref TEXT NOT NULL,
            currency TEXT NOT NULL, status TEXT NOT NULL, entries_json TEXT NOT NULL,
            confirmed_by TEXT, confirmed_at TEXT, updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, supplier_id, invoice_ref, currency)
        )"""
    )
    legacy_pr = {
        "id": "pr-legacy-1",
        "tenant_id": "t-harbourline",
        "idempotency_key": "idem-leg-1",
        "transaction_id": "TX-LEG-1",
        "supplier_id": "SUP-VN-ANPHU",
        "invoice_ref": "INV-APG/26/11",
        "amount": "12345.675",
        "currency": "USD",
        "due_basis": "against_copy_bl",
        "created_at": "2026-12-01T00:00:00+00:00",
    }
    conn.execute(
        """INSERT INTO payment_requests VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            legacy_pr["id"], legacy_pr["tenant_id"], legacy_pr["idempotency_key"],
            legacy_pr["transaction_id"], legacy_pr["supplier_id"], legacy_pr["invoice_ref"],
            legacy_pr["amount"], legacy_pr["currency"], legacy_pr["due_basis"],
            json.dumps(legacy_pr), legacy_pr["created_at"], legacy_pr["created_at"],
        ),
    )
    conn.execute(
        """INSERT INTO payment_history VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            "t-harbourline", "SUP-VN-ANPHU", "INV-APG/26/11", "USD",
            "CONFIRMED_NONE", "[]", "controller@harbourline.hk",
            "2026-12-01T01:00:00+00:00", "2026-12-01T01:00:00+00:00",
        ),
    )
    conn.commit()
    conn.close()

    store = RunStore(str(db_path))
    try:
        # 1. Legacy PR row backfilled & discoverable via normalized key INVAPG2611
        hits = store.find_payment_requests("t-harbourline", "SUP-VN-ANPHU", "INVAPG2611")
        assert len(hits) == 1
        assert hits[0]["id"] == "pr-legacy-1"
        assert Decimal(str(hits[0]["amount"])) == Decimal("12345.675")

        # 2. Legacy payment_history row keeps source=None -> missing provenance (never fabricated)
        svc = PaymentRequestService(store)
        hist = svc.get_payment_history("t-harbourline", "SUP-VN-ANPHU", "INV-APG/26/11", "USD")
        assert hist.status == PaymentHistoryStatus.CONFIRMED_NONE
        assert hist.source is None
        assert hist.has_valid_provenance is False
    finally:
        store._db.close()


def test_payment_history_source_provenance_and_hash_sensitivity(tmp_path):
    """Verify UNKNOWN / CONFIRMED_NONE / RECORDED source provenance and history_hash sensitivity."""
    from app.domain.context_builder import compute_history_hash

    store = RunStore(str(tmp_path / "hist_source.sqlite"))
    try:
        svc = PaymentRequestService(store)

        # 1. UNKNOWN: no source, total_paid_amount is None
        h_unk = svc.get_payment_history("t-harbourline", "SUP-1", "INV-SRC-1", "USD")
        assert h_unk.status == PaymentHistoryStatus.UNKNOWN
        assert h_unk.source is None
        assert h_unk.total_paid_amount is None
        assert h_unk.has_valid_provenance is False

        # 2. CONFIRMED_NONE with explicit server source & confirmed_by
        h_none_1 = svc.confirm_no_prior_payments(
            "t-harbourline", "SUP-1", "INV-SRC-1", "USD",
            confirmed_by="controller@harbourline.hk",
            source="erp_ap_ledger_export",
        )
        assert h_none_1.status == PaymentHistoryStatus.CONFIRMED_NONE
        assert h_none_1.source == "erp_ap_ledger_export"
        assert h_none_1.total_paid_amount == Decimal("0")
        assert h_none_1.has_valid_provenance is True

        # Changing source provenance must change history_hash (stale detection)
        h_none_2 = svc.confirm_no_prior_payments(
            "t-harbourline", "SUP-1", "INV-SRC-1", "USD",
            confirmed_by="controller@harbourline.hk",
            source="bank_statement_reconciliation",
        )
        assert compute_history_hash(h_none_1) != compute_history_hash(h_none_2)

        # 3. RECORDED preserves entry.source, confirmed_by, and exact Decimal
        entry = PaymentHistoryEntry(
            entry_id="PAY-SRC-01",
            supplier_id="SUP-1",
            invoice_ref="INV-SRC-1",
            amount=Decimal("2500.125"),
            currency="USD",
            kind="deposit",
            source="hsbc_statement_csv",
            confirmed_by="treasury@harbourline.hk",
            confirmed_at=datetime.now(timezone.utc),
        )
        h_rec = svc.record_payment_history_entry("t-harbourline", entry)
        assert h_rec.status == PaymentHistoryStatus.RECORDED
        assert h_rec.source == "hsbc_statement_csv"
        assert h_rec.total_paid_amount == Decimal("2500.125")
        assert h_rec.has_valid_provenance is True
    finally:
        store._db.close()


def test_concurrent_idempotent_create_vs_cross_transaction_duplicate(tmp_path):
    """Idempotent retry returns single PR; distinct requests for same normalized invoice create separate PRs for S4 RULE-036."""
    from concurrent.futures import ThreadPoolExecutor

    store = RunStore(str(tmp_path / "conc_pr.sqlite"))
    try:
        svc = PaymentRequestService(store)
        req_idem = PaymentRequestCreate(
            supplier_id="SUP-VN-ANPHU",
            invoice_ref="INV-APG/26/11",
            amount=Decimal("5000.00"),
            currency="USD",
            due_basis="deposit",
            transaction_id="TX-A",
            idempotency_key="idem-conc-1",
        )

        def _create(_):
            return svc.create("t-harbourline", req_idem, created_by="ap.bot")[0].id

        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(_create, range(4)))
        assert len(set(ids)) == 1

        # Distinct business payment request for same normalized invoice on another transaction
        pr_dup, _, dedup = svc.create(
            "t-harbourline",
            PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INVAPG2611",
                amount=Decimal("5000.00"),
                currency="USD",
                due_basis="deposit",
                transaction_id="TX-B",
                idempotency_key="idem-conc-2",
            ),
            created_by="ap.bot",
        )
        assert dedup is False
        all_for_inv = store.find_payment_requests("t-harbourline", "SUP-VN-ANPHU", "INV-APG/26/11")
        assert len(all_for_inv) == 2
        assert {r["transaction_id"] for r in all_for_inv} == {"TX-A", "TX-B"}
    finally:
        store._db.close()


def test_legacy_duplicate_idempotency_keys_fail_closed_without_deleting_data(tmp_path):
    """Legacy duplicate (tenant_id, idempotency_key) rows must NOT be silently ignored or deleted;
    RunStore sets idempotency_index_error and fails closed on new Payment Request creation."""
    import sqlite3

    db_path = tmp_path / "dup_legacy.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """CREATE TABLE payment_requests (
            pr_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, idempotency_key TEXT,
            transaction_id TEXT, supplier_id TEXT NOT NULL, invoice_ref TEXT NOT NULL,
            amount TEXT NOT NULL, currency TEXT NOT NULL, due_basis TEXT NOT NULL,
            detail_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )"""
    )
    for pr_id in ("pr-dup-1", "pr-dup-2"):
        row = {
            "id": pr_id,
            "tenant_id": "t-harbourline",
            "idempotency_key": "legacy-dup-key",
            "transaction_id": "TX-DUP",
            "supplier_id": "SUP-1",
            "invoice_ref": "INV-DUP-1",
            "amount": "100.00",
            "currency": "USD",
            "due_basis": "deposit",
            "created_at": "2026-12-01T00:00:00+00:00",
        }
        conn.execute(
            "INSERT INTO payment_requests VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                row["id"], row["tenant_id"], row["idempotency_key"], row["transaction_id"],
                row["supplier_id"], row["invoice_ref"], row["amount"], row["currency"],
                row["due_basis"], json.dumps(row), row["created_at"], row["created_at"],
            ),
        )
    conn.commit()
    conn.close()

    store = RunStore(str(db_path))
    try:
        assert store.idempotency_index_error is not None
        assert "legacy-dup-key" in store.idempotency_index_error
        assert "ux_pr_tenant_idem" in store.idempotency_index_error

        # Legacy data must NOT be deleted automatically
        cnt = store._one("SELECT COUNT(*) AS c FROM payment_requests")["c"]
        assert cnt == 2

        # New Payment Request writes must fail closed
        svc = PaymentRequestService(store)
        with pytest.raises(RuntimeError, match="ux_pr_tenant_idem"):
            svc.create(
                "t-harbourline",
                PaymentRequestCreate(
                    supplier_id="SUP-1",
                    invoice_ref="INV-NEW-1",
                    amount=Decimal("200.00"),
                    currency="USD",
                    due_basis="deposit",
                    idempotency_key="new-key",
                ),
                created_by="ap.test",
            )
    finally:
        store._db.close()


def test_concurrent_idempotency_two_independent_connections_sqlite(tmp_path):
    """Two independent RunStore connections racing on the same key must rely on DB unique index."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    db_path = tmp_path / "two_conn_idem.sqlite"
    store1 = RunStore(str(db_path))
    store2 = RunStore(str(db_path))
    try:
        assert store1.idempotency_index_error is None
        assert store2.idempotency_index_error is None
        svc1 = PaymentRequestService(store1)
        svc2 = PaymentRequestService(store2)

        # 1. Same key + same payload across 2 independent connections -> single PR
        req_same = PaymentRequestCreate(
            supplier_id="SUP-VN-ANPHU",
            invoice_ref="INV-APG/26/11",
            amount=Decimal("3200.50"),
            currency="USD",
            due_basis="deposit",
            transaction_id="TX-RACE-1",
            idempotency_key="idem-2conn-same",
        )
        barrier = threading.Barrier(2)

        def _run_same(svc: PaymentRequestService) -> str:
            barrier.wait()
            pr, _, _ = svc.create("t-harbourline", req_same, created_by="ap.race")
            return pr.id

        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(_run_same, (svc1, svc2)))
        assert len(set(ids)) == 1
        assert len(store1.find_payment_requests("t-harbourline", "SUP-VN-ANPHU", "INVAPG2611")) == 1

        # 2. Same key + different payload across 2 independent connections -> IdempotencyConflictError
        req_a = PaymentRequestCreate(
            supplier_id="SUP-VN-ANPHU",
            invoice_ref="INV-APG/26/12",
            amount=Decimal("1000.00"),
            currency="USD",
            due_basis="deposit",
            idempotency_key="idem-2conn-conflict",
        )
        req_b = PaymentRequestCreate(
            supplier_id="SUP-VN-ANPHU",
            invoice_ref="INV-APG/26/12",
            amount=Decimal("9999.00"),
            currency="USD",
            due_basis="deposit",
            idempotency_key="idem-2conn-conflict",
        )
        barrier2 = threading.Barrier(2)

        def _run_conflict(pair):
            svc, req = pair
            barrier2.wait()
            try:
                pr, _, _ = svc.create("t-harbourline", req, created_by="ap.race")
                return ("ok", pr.id)
            except IdempotencyConflictError:
                return ("conflict", None)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(_run_conflict, ((svc1, req_a), (svc2, req_b))))
        kinds = sorted(k for k, _ in outcomes)
        assert kinds == ["conflict", "ok"]
        assert len(store1.find_payment_requests("t-harbourline", "SUP-VN-ANPHU", "INVAPG2612")) == 1
    finally:
        store1._db.close()
        store2._db.close()


def test_d03_save_payment_request_rejects_cross_tenant_same_id_overwrite(tmp_path):
    """D-03: Tenant B attempting to upsert with Tenant A's pr_id is refused without modifying Tenant A."""
    store = RunStore(str(tmp_path / "d03_tenant.sqlite"))
    try:
        pr_a = {
            "id": "PR-SHARED-ID-1",
            "tenant_id": "tenant-A",
            "supplier_id": "SUP-1",
            "invoice_ref": "INV-100",
            "amount": "5000.00",
            "currency": "USD",
            "due_basis": "deposit",
            "created_by": "ap.a",
            "created_at": "2026-12-20T00:00:00+00:00",
        }
        store.save_payment_request(pr_a)

        pr_b = {**pr_a, "tenant_id": "tenant-B", "amount": "1.00"}
        with pytest.raises(PermissionError, match="cross-tenant overwrite refused"):
            store.save_payment_request(pr_b)

        # Tenant A's record remains completely intact
        loaded_a = store.get_payment_request("tenant-A", "PR-SHARED-ID-1")
        assert loaded_a is not None and loaded_a["amount"] == "5000.00"
        assert store.get_payment_request("tenant-B", "PR-SHARED-ID-1") is None
    finally:
        store._db.close()


def test_d04_payment_history_normalized_lookup_and_collision_fail_closed(tmp_path):
    """D-04: Normalized history lookup matches separator variants, isolates tenant/currency, and fails closed on collision."""
    store = RunStore(str(tmp_path / "d04_hist.sqlite"))
    try:
        store.save_payment_history(
            "t-harbourline", "SUP-VN-ANPHU", "INV-APG/26/11", "USD",
            "CONFIRMED_NONE", [], source="erp_ap_ledger_export",
            confirmed_by="controller@harbourline.hk", confirmed_at="2026-12-20T00:00:00+00:00",
        )
        # Normalized variants match unambiguously
        rec = store.get_payment_history_record("t-harbourline", "SUP-VN-ANPHU", "INVAPG2611", "USD")
        assert rec is not None and rec["status"] == "CONFIRMED_NONE" and rec["source"] == "erp_ap_ledger_export"
        rec2 = store.get_payment_history_record("t-harbourline", "SUP-VN-ANPHU", "inv apg 2611", "USD")
        assert rec2 is not None and rec2["status"] == "CONFIRMED_NONE"

        # Different tenant / currency / supplier stay isolated (None -> UNKNOWN)
        assert store.get_payment_history_record("t-other", "SUP-VN-ANPHU", "INVAPG2611", "USD") is None
        assert store.get_payment_history_record("t-harbourline", "SUP-VN-ANPHU", "INVAPG2611", "EUR") is None
        assert store.get_payment_history_record("t-harbourline", "SUP-OTHER", "INVAPG2611", "USD") is None

        # Conflicting normalized rows -> fail closed (None -> UNKNOWN, never silently merged)
        store.save_payment_history(
            "t-harbourline", "SUP-VN-ANPHU", "INV APG 26 11", "USD",
            "RECORDED", [{"entry_id": "e1", "supplier_id": "SUP-VN-ANPHU", "invoice_ref": "INV APG 26 11",
                          "amount": "100.00", "currency": "USD", "kind": "deposit",
                          "source": "bank", "confirmed_by": "ctrl", "confirmed_at": "2026-12-20T00:00:00+00:00"}],
            source="bank", confirmed_by="ctrl", confirmed_at="2026-12-20T00:00:00+00:00",
        )
        assert store.get_payment_history_record("t-harbourline", "SUP-VN-ANPHU", "INVAPG2611", "USD") is None
    finally:
        store._db.close()


def test_d02_competing_payment_request_marks_prior_snapshot_stale(tmp_path):
    """D-02: Creating a competing PR on the same normalized invoice triggers duplicate_context_changed stale reason."""
    store = RunStore(str(tmp_path / "d02_dup_stale.sqlite"))
    try:
        svc = PaymentRequestService(store)
        pr1, meta1, _ = svc.create(
            "t-harbourline",
            PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INV-APG/26/99",
                amount=Decimal("5000.00"),
                currency="USD",
                due_basis="deposit",
                transaction_id="TX-1",
            ),
            created_by="ap.1",
        )
        assert meta1.stale is False

        # Second competing PR for same normalized invoice on another transaction
        svc.create(
            "t-harbourline",
            PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INVAPG2699",
                amount=Decimal("5000.00"),
                currency="USD",
                due_basis="deposit",
                transaction_id="TX-2",
            ),
            created_by="ap.2",
        )
        meta1_after = svc.context_builder.inspect_payment_request_context("t-harbourline", pr1)
        assert meta1_after.stale is True
        assert "duplicate_context_changed" in meta1_after.stale_reasons
        assert meta1_after.snapshot_hash != meta1.snapshot_hash
    finally:
        store._db.close()


# --------------------------------------------------------------------------- #
# PostgreSQL integration tests (aligned with backend-ci.yml TG_PG_URL)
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


def test_payment_request_postgres_migration_and_concurrent_idempotency():
    pg_base = os.environ.get("TG_PG_URL") or os.environ.get("TG_TEST_POSTGRES_URL")
    if not pg_base:
        pytest.skip("set TG_PG_URL to run PostgreSQL tests")
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import psycopg

    db_name = "tg_s1_mig_" + uuid.uuid4().hex[:8]
    with psycopg.connect(pg_base, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {db_name}")
    pg_url = f"{pg_base.rsplit('/', 1)[0]}/{db_name}"
    try:
        # 1. Seed pre-migration PostgreSQL tables (no invoice_ref_norm, no payment_history.source)
        with psycopg.connect(pg_url, autocommit=True) as conn:
            conn.execute(
                """CREATE TABLE payment_requests (
                    pr_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, idempotency_key TEXT,
                    transaction_id TEXT, supplier_id TEXT NOT NULL, invoice_ref TEXT NOT NULL,
                    amount TEXT NOT NULL, currency TEXT NOT NULL, due_basis TEXT NOT NULL,
                    detail_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                )"""
            )
            conn.execute(
                """CREATE TABLE payment_history (
                    tenant_id TEXT NOT NULL, supplier_id TEXT NOT NULL, invoice_ref TEXT NOT NULL,
                    currency TEXT NOT NULL, status TEXT NOT NULL, entries_json TEXT NOT NULL,
                    confirmed_by TEXT, confirmed_at TEXT, updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, supplier_id, invoice_ref, currency)
                )"""
            )
            legacy_pr = {
                "id": "pr-pg-legacy-1",
                "tenant_id": "t-harbourline",
                "idempotency_key": "pg-leg-idem-1",
                "transaction_id": "TX-PG-LEG-1",
                "supplier_id": "SUP-VN-ANPHU",
                "invoice_ref": "INV-APG/26/11",
                "amount": "12345.675",
                "currency": "USD",
                "due_basis": "against_copy_bl",
                "created_at": "2026-12-01T00:00:00+00:00",
            }
            conn.execute(
                "INSERT INTO payment_requests VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    legacy_pr["id"], legacy_pr["tenant_id"], legacy_pr["idempotency_key"],
                    legacy_pr["transaction_id"], legacy_pr["supplier_id"], legacy_pr["invoice_ref"],
                    legacy_pr["amount"], legacy_pr["currency"], legacy_pr["due_basis"],
                    json.dumps(legacy_pr), legacy_pr["created_at"], legacy_pr["created_at"],
                ),
            )
            conn.execute(
                "INSERT INTO payment_history VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    "t-harbourline", "SUP-VN-ANPHU", "INV-APG/26/11", "USD",
                    "CONFIRMED_NONE", "[]", "controller@harbourline.hk",
                    "2026-12-01T01:00:00+00:00", "2026-12-01T01:00:00+00:00",
                ),
            )

        # 2. Open two independent RunStore connections (triggers additive migration + backfill + unique index)
        store1 = RunStore(pg_url)
        store2 = RunStore(pg_url)
        try:
            assert store1.idempotency_index_error is None
            assert store2.idempotency_index_error is None

            # Verify unique index ux_pr_tenant_idem exists in PostgreSQL
            idx = store1._one(
                "SELECT indexname FROM pg_indexes WHERE tablename='payment_requests' AND indexname='ux_pr_tenant_idem'"
            )
            assert idx is not None

            # Verify invoice_ref_norm backfill
            hits = store1.find_payment_requests("t-harbourline", "SUP-VN-ANPHU", "INVAPG2611")
            assert len(hits) == 1 and hits[0]["id"] == "pr-pg-legacy-1"
            assert Decimal(str(hits[0]["amount"])) == Decimal("12345.675")

            # Verify legacy payment_history.source stays None (never fabricated)
            svc1 = PaymentRequestService(store1)
            svc2 = PaymentRequestService(store2)
            hist = svc1.get_payment_history("t-harbourline", "SUP-VN-ANPHU", "INV-APG/26/11", "USD")
            assert hist.status == PaymentHistoryStatus.CONFIRMED_NONE
            assert hist.source is None
            assert hist.has_valid_provenance is False

            # 3. Concurrent idempotency across 2 independent PostgreSQL connections (same key, same payload)
            req_same = PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INV-PG-RACE-1",
                amount=Decimal("4400.25"),
                currency="USD",
                due_basis="deposit",
                idempotency_key="pg-2conn-same",
            )
            b1 = threading.Barrier(2)

            def _pg_same(svc: PaymentRequestService) -> str:
                b1.wait()
                return svc.create("t-harbourline", req_same, created_by="pg.race")[0].id

            with ThreadPoolExecutor(max_workers=2) as pool:
                ids = list(pool.map(_pg_same, (svc1, svc2)))
            assert len(set(ids)) == 1

            # 4. Concurrent idempotency conflict (same key, different payload)
            req_a = PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INV-PG-RACE-2",
                amount=Decimal("1000.00"),
                currency="USD",
                due_basis="deposit",
                idempotency_key="pg-2conn-conflict",
            )
            req_b = PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INV-PG-RACE-2",
                amount=Decimal("9999.00"),
                currency="USD",
                due_basis="deposit",
                idempotency_key="pg-2conn-conflict",
            )
            b2 = threading.Barrier(2)

            def _pg_conflict(pair):
                svc, req = pair
                b2.wait()
                try:
                    return ("ok", svc.create("t-harbourline", req, created_by="pg.race")[0].id)
                except IdempotencyConflictError:
                    return ("conflict", None)

            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(_pg_conflict, ((svc1, req_a), (svc2, req_b))))
            assert sorted(k for k, _ in outcomes) == ["conflict", "ok"]
        finally:
            store1._db.close()
            store2._db.close()
    finally:
        with psycopg.connect(pg_base, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE)")
