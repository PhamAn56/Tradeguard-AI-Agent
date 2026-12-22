"""S1-A End-to-End PDF Integration (Cases 1-4), Evidence Contract & 5-Trigger Snapshot Lifecycle Tests."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.v1.endpoints.web import create_app
from app.core.paths import SYNTHETIC_DIR
from app.documents.parsers.synthetic_render import render_case
from app.policies.catalog import V1_TO_RULE
from app.repositories.store import RunStore
from app.domain.payment_request import PaymentRequestService
from app.tools.registry.case_tools import build_registry, build_workspace


def _headers(role: str = "controller", actor: str = "ctl-s1-e2e", tenant: str = "t-s1-e2e") -> dict[str, str]:
    return {"X-Role": role, "X-Actor-Id": actor, "X-Tenant-Id": tenant}


def _write_master_dir(master_dir: Path, case: dict, *, tenant: str = "t-s1-e2e") -> Path:
    master_dir.mkdir(parents=True, exist_ok=True)
    vb = case["verified_beneficiary"]
    sup = case["supplier_id"]
    po = case["po"]
    terms = {
        "method": "TT",
        "deposit_pct": "30",
        "deposit_received": True,
        "balance_condition": "against copy B/L",
    }
    master_doc = {
        "tenant_id": tenant,
        "suppliers": [
            {
                "supplier_id": sup,
                "names": [vb["beneficiary_name"]],
                "verified_beneficiary": {
                    "supplier_id": sup,
                    "beneficiary_name": vb["beneficiary_name"],
                    "account_number": vb["account_number"],
                    "swift": vb["swift"],
                    "bank_name": vb["bank_name"],
                    "currency": vb["currency"],
                    "allowed_email_domains": vb.get("allowed_email_domains", []),
                    "verified_by": vb.get("verified_by", "controller@harbourline.hk"),
                    "verified_at": vb.get("verified_at", "2026-12-01T00:00:00+00:00"),
                    "method": vb.get("method", "callback_on_file"),
                },
                "payment_terms": terms,
                "callback_contact": {
                    "name": "Chief Accountant",
                    "phone": "+84 28 3822 4410",
                    "source": "supplier onboarding pack",
                },
            }
        ],
        "approved_pos": [
            {
                "po_number": po["po_number"]["value"],
                "version": po.get("version", 2),
                "approved_by": po.get("approved_by", "merchandiser@harbourline.hk"),
                "supplier_id": sup,
                "payment_terms": terms,
            }
        ],
    }
    p = master_dir / f"{tenant}.json"
    p.write_text(json.dumps(master_doc, indent=2), encoding="utf-8")
    return p


def _seed_history(store: RunStore, case: dict, *, tenant: str = "t-s1-e2e") -> None:
    store.save_payment_history(
        tenant,
        case["supplier_id"],
        case["invoice"]["invoice_number"]["value"],
        case["invoice"]["currency"]["value"],
        "CONFIRMED_NONE",
        [],
        source="erp_ap_ledger_export",
        confirmed_by="ctl-s1-e2e",
        confirmed_at=datetime.now(timezone.utc).isoformat(),
    )


def _create_pr_and_upload_pdfs(
    client: TestClient,
    case: dict,
    *,
    tenant: str = "t-s1-e2e",
    omit_doc_prefix: str | None = None,
) -> tuple[str, dict]:
    inv_no = case["invoice"]["invoice_number"]["value"]
    pi = case.get("payment_instruction") or {}
    amt = (pi.get("amount") or {}).get("value") or case["invoice"]["total"]["value"]
    curr = (pi.get("currency") or {}).get("value") or case["invoice"]["currency"]["value"]

    pr_resp = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": case["supplier_id"],
            "invoice_ref": inv_no,
            "amount": str(amt),
            "currency": curr,
            "due_basis": "against_copy_bl",
        },
        headers=_headers("ap", "ap-s1-e2e", tenant),
    )
    assert pr_resp.status_code == 200, pr_resp.text
    pr_body = pr_resp.json()
    pr_id = (pr_body.get("payment_request") or pr_body)["id"]

    rendered = render_case(case, "pdf")
    files = [
        ("files", (fname, blob, "application/pdf"))
        for fname, blob in rendered.items()
        if omit_doc_prefix is None or not fname.startswith(omit_doc_prefix)
    ]
    up = client.post(
        f"/api/payment-requests/{pr_id}/documents",
        files=files,
        headers=_headers("ap", "ap-s1-e2e", tenant),
    )
    assert up.status_code == 200, up.text
    return pr_id, up.json()


def test_e2e_pdf_case1_clean_valid_upload_extract_gate_ready_and_approve(tmp_path: Path, monkeypatch):
    """Case 1 PDF E2E: Upload PDFs -> Extract -> Snapshot -> Policy Gate READY (0 agent calls) -> Approve."""
    db = str(tmp_path / "case1.sqlite")
    master_dir = tmp_path / "master"
    case1 = json.loads((SYNTHETIC_DIR / "case1_clean.json").read_text(encoding="utf-8"))
    _write_master_dir(master_dir, case1)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master_dir)
    app = create_app(db)
    store = RunStore(db)
    _seed_history(store, case1)

    with TestClient(app) as client:
        pr_id, up = _create_pr_and_upload_pdfs(client, case1)
        run_id = up["run"]["run_id"]

        ev = client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_headers("controller"))
        assert ev.status_code == 200, ev.text
        ev_body = ev.json()
        assert ev_body["gate_after"] == "READY"
        assert ev_body["ran"] is False  # Agent must NOT run when Policy Gate is READY

        # Approval succeeds for cfo (controller cannot approve payments under RBAC)
        appr = client.post(
            f"/api/runs/{run_id}/review",
            json={"action": "approve", "reviewer": "cfo-s1-e2e", "note": "Clean PDF verified"},
            headers=_headers("cfo", "cfo-s1-e2e"),
        )
        assert appr.status_code == 200, appr.text
        st_after = store.load(run_id, "t-s1-e2e")
        assert st_after is not None and st_after["status"] in ("approved", "approved_step_1")
        assert pr_id


def test_e2e_pdf_case2_mismatch_extract_gate_blocked_and_no_auto_approve(tmp_path: Path, monkeypatch):
    """Case 2 PDF E2E: PO/Invoice mismatch -> S4 Policy Gate BLOCKED (RULE-008) -> Approval blocked (409)."""
    db = str(tmp_path / "case2.sqlite")
    master_dir = tmp_path / "master"
    case2 = json.loads((SYNTHETIC_DIR / "case2_mismatch.json").read_text(encoding="utf-8"))
    _write_master_dir(master_dir, case2)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master_dir)
    app = create_app(db)
    store = RunStore(db)
    _seed_history(store, case2)

    with TestClient(app) as client:
        _, up = _create_pr_and_upload_pdfs(client, case2)
        run_id = up["run"]["run_id"]

        ev = client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_headers("controller"))
        assert ev.status_code == 200, ev.text
        assert ev.json()["gate_after"] in ("BLOCKED", "NEEDS_REVIEW")

        ledger = client.get(f"/api/runs/{run_id}/ledger", headers=_headers("controller")).json()
        assert ledger["readiness"] in ("BLOCKED", "NEEDS_REVIEW")
        assert ledger["obligations"]["OBL-COM"]["status"] == "FAILED"

        # CFO cannot approve a non-READY run (409)
        appr = client.post(
            f"/api/runs/{run_id}/review",
            json={"action": "approve", "reviewer": "cfo-s1-e2e", "note": "Attempt unsafe approve"},
            headers=_headers("cfo", "cfo-s1-e2e"),
        )
        assert appr.status_code == 409


def test_e2e_pdf_case3_beneficiary_change_blocked_and_bank_proposal_forbidden(tmp_path: Path, monkeypatch):
    """Case 3 PDF E2E: Beneficiary bank change -> BLOCKED (OBL-BEN FAILED), bank fields cannot be proposed."""
    db = str(tmp_path / "case3.sqlite")
    master_dir = tmp_path / "master"
    case3 = json.loads((SYNTHETIC_DIR / "case3_beneficiary_change.json").read_text(encoding="utf-8"))
    _write_master_dir(master_dir, case3)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master_dir)
    app = create_app(db)
    store = RunStore(db)
    _seed_history(store, case3)

    with TestClient(app) as client:
        _, up = _create_pr_and_upload_pdfs(client, case3)
        run_id = up["run"]["run_id"]

        ev = client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_headers("controller"))
        assert ev.status_code == 200, ev.text
        assert ev.json()["gate_after"] == "BLOCKED"

        ledger = client.get(f"/api/runs/{run_id}/ledger", headers=_headers("controller")).json()
        assert ledger["obligations"]["OBL-BEN"]["status"] == "FAILED"

        # Verify Agent cannot propose bank account via case_tools (Invariant 4 — rejected at schema enum + policy)
        st = store.load(run_id, "t-s1-e2e")
        assert st is not None
        ws = build_workspace(st, store, master_dir=master_dir)
        reg = build_registry()
        doc_id = next(iter(ws.known_doc_ids()))
        res = reg.execute(
            "propose_fact",
            {
                "field_name": "account_number",
                "value": "999988887777",
                "source_ref": doc_id,
                "rationale": "Attempt forbidden bank override",
            },
            {"propose_fact"},
            ws,
        )
        assert res.ok is False and (res.denied or "bad arguments" in (res.error or ""))


def test_e2e_pdf_case4_missing_bl_then_revision_invalidates_old_snapshot_and_reaches_ready(tmp_path: Path, monkeypatch):
    """Case 4 PDF E2E: Missing B/L -> not READY -> Upload full revision -> old run superseded, new run READY."""
    db = str(tmp_path / "case4.sqlite")
    master_dir = tmp_path / "master"
    case1 = json.loads((SYNTHETIC_DIR / "case1_clean.json").read_text(encoding="utf-8"))
    _write_master_dir(master_dir, case1)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master_dir)
    app = create_app(db)
    store = RunStore(db)
    _seed_history(store, case1)

    with TestClient(app) as client:
        # Revision 1: omit bill_of_lading PDF -> fail-closed (never READY)
        pr_id, up1 = _create_pr_and_upload_pdfs(client, case1, omit_doc_prefix="bill_of_lading")
        run1 = up1["run"]["run_id"]
        ev1 = client.post(f"/api/runs/{run1}/evaluate", json={"variant": "v1_75"}, headers=_headers("controller"))
        assert ev1.status_code == 200
        assert ev1.json()["gate_after"] in ("BLOCKED", "NEEDS_REVIEW", "NOT_ASSESSED")
        snap1 = store.load(run1, "t-s1-e2e")["context_hash"]

        # Revision 2: upload full PDF set including bill_of_lading
        rendered_full = render_case(case1, "pdf")
        files_full = [("files", (fname, blob, "application/pdf")) for fname, blob in rendered_full.items()]
        up2 = client.post(
            f"/api/payment-requests/{pr_id}/documents",
            files=files_full,
            headers=_headers("ap", "ap-s1-e2e"),
        )
        assert up2.status_code == 200, up2.text
        run2 = up2.json()["run"]["run_id"]
        assert run2 != run1

        # Old run is superseded and cannot be approved
        old_state = store.load(run1, "t-s1-e2e")
        assert old_state["status"] == "superseded"
        appr_old = client.post(
            f"/api/runs/{run1}/review",
            json={"action": "approve", "reviewer": "cfo-s1-e2e", "note": "Stale revision"},
            headers=_headers("cfo", "cfo-s1-e2e"),
        )
        assert appr_old.status_code == 409

        # New run evaluates to READY with rotated snapshot hash
        ev2 = client.post(f"/api/runs/{run2}/evaluate", json={"variant": "v1_75"}, headers=_headers("controller"))
        assert ev2.status_code == 200
        assert ev2.json()["gate_after"] == "READY"
        snap2 = store.load(run2, "t-s1-e2e")["context_hash"]
        assert snap2 != snap1


def test_evidence_contract_valid_fabricated_cross_tenant_and_trusted_master_invalidation(tmp_path: Path, monkeypatch):
    """S1-A.2 & S1-A.3: Validate evidence references (valid/fake/cross-tenant) and trusted master data snapshot invalidation."""
    db = str(tmp_path / "evidence.sqlite")
    master_dir = tmp_path / "master"
    case1 = json.loads((SYNTHETIC_DIR / "case1_clean.json").read_text(encoding="utf-8"))
    master_a_path = _write_master_dir(master_dir, case1, tenant="tenant-a")
    _write_master_dir(master_dir, case1, tenant="tenant-b")
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master_dir)
    app = create_app(db)
    store = RunStore(db)
    _seed_history(store, case1, tenant="tenant-a")
    _seed_history(store, case1, tenant="tenant-b")

    with TestClient(app) as client:
        _, up_a = _create_pr_and_upload_pdfs(client, case1, tenant="tenant-a")
        _, up_b = _create_pr_and_upload_pdfs(client, case1, tenant="tenant-b")
        run_a = up_a["run"]["run_id"]
        run_b = up_b["run"]["run_id"]

        client.post(f"/api/runs/{run_a}/evaluate", json={"variant": "v1_75"}, headers=_headers("controller", tenant="tenant-a"))
        st_a = store.load(run_a, "tenant-a")
        st_b = store.load(run_b, "tenant-b")
        assert st_a is not None and st_b is not None

        ws_a = build_workspace(st_a, store, master_dir=master_dir)
        ws_b = build_workspace(st_b, store, master_dir=master_dir)
        reg = build_registry()

        valid_doc_a = next(iter(ws_a.known_doc_ids()))
        # Valid doc_id in tenant-a succeeds
        ok_res = reg.execute(
            "create_task",
            {"owner_role": "AP", "title": "Check invoice", "closes": "OBL-COM", "evidence_refs": [valid_doc_a]},
            {"create_task"},
            ws_a,
        )
        assert ok_res.ok is True

        # Fabricated doc_id is rejected
        fake_res = reg.execute(
            "create_task",
            {"owner_role": "AP", "title": "Fake ref", "closes": "OBL-COM", "evidence_refs": ["doc-fabricated-999"]},
            {"create_task"},
            ws_a,
        )
        assert fake_res.ok is False and fake_res.denied is True

        # Cross-tenant doc_id from tenant-b (distinct doc_id) is rejected in tenant-a
        foreign_only = [d for d in ws_b.known_doc_ids() if d not in ws_a.known_doc_ids()]
        if foreign_only:
            xt_res = reg.execute(
                "create_task",
                {"owner_role": "AP", "title": "Cross-tenant ref", "closes": "OBL-COM", "evidence_refs": [foreign_only[0]]},
                {"create_task"},
                ws_a,
            )
            assert xt_res.ok is False and xt_res.denied is True

        # Verify canonical V1_TO_RULE mapping consistency
        assert V1_TO_RULE["PAY-002"] == "RULE-021"
        assert V1_TO_RULE["DOC-023"] == "RULE-008"
        assert V1_TO_RULE["SHP-010"] == "RULE-018"

        # 5th Snapshot Trigger: Trusted Master Data mutation invalidates READY approval (409 stale_context)
        ledger_before = client.get(f"/api/runs/{run_a}/ledger", headers=_headers("controller", tenant="tenant-a")).json()
        assert ledger_before["stale"] == []

        mutated = json.loads(master_a_path.read_text(encoding="utf-8"))
        mutated["suppliers"][0]["verified_beneficiary"]["account_number"] = "7777666655554"
        master_a_path.write_text(json.dumps(mutated, indent=2), encoding="utf-8")

        ledger_after = client.get(f"/api/runs/{run_a}/ledger", headers=_headers("controller", tenant="tenant-a")).json()
        assert "master_changed" in ledger_after["stale"]
        assert ledger_after["approval"]["can_approve"] is False

        appr_stale = client.post(
            f"/api/runs/{run_a}/review",
            json={"action": "approve", "reviewer": "cfo-s1-e2e", "note": "After master mutation"},
            headers=_headers("cfo", "cfo-s1-e2e", tenant="tenant-a"),
        )
        assert appr_stale.status_code == 409
