"""TASK B (S1-05, S1-06, INT-07): Human-confirmed Fact Contract, Negative Guards & Case 2 E2E."""

from __future__ import annotations

import copy
from decimal import Decimal

import pytest
from pydantic import ValidationError

import make_fixtures
from app.agents.orchestrator.graph import Engine
from app.domain.confirmed_facts import (
    ConfirmedFactError,
    HumanConfirmedFact,
    attach_confirmed_facts_to_context,
)
from app.domain.payment_request import PaymentRequestService
from app.policies.evaluate import evaluate_run
from app.policies.readiness import readiness_of
from app.repositories.store import RunStore
from app.schemas.v2_contracts import PaymentRequestCreate
from app.skills.po_reconstruction.reconstruct import reconstruct_po_timeline


def test_case2_e2e_po_amendment_human_confirmation_snapshot_and_reverification(tmp_path):
    """Case 2 E2E: PO/Invoice mismatch + email amendment -> SKILL-003 proposal (pending human) ->
    Merchandiser confirms fact -> new snapshot created without mutating original PO -> S4 re-verifies."""
    store = RunStore(str(tmp_path / "case2_e2e.sqlite"))
    try:
        raw = make_fixtures._fix_versions(copy.deepcopy(make_fixtures.clean_case()))
        tenant = raw["tenant_id"]
        supplier = raw["supplier_id"]

        # Introduce Case 2 price mismatch on invoice line 1 (5.50 -> 5.95)
        raw["invoice"]["lines"][1]["unit_price"]["value"] = "5.95"
        raw["invoice"]["lines"][1]["amount"]["value"] = "7140.00"
        raw["invoice"]["total"]["value"] = "13540.00"
        raw["payment_instruction"]["amount"]["value"] = "13540.00"
        orig_po_price = raw["po"]["lines"][1]["unit_price"]["value"]
        orig_po_approved = raw["po"]["approved"]

        svc = PaymentRequestService(store)
        svc.confirm_no_prior_payments(
            tenant, supplier, "INV-APG-2611", "USD",
            confirmed_by="controller@harbourline.hk",
            source="erp_ap_ledger_export",
        )
        pr, meta0, _ = svc.create(
            tenant,
            PaymentRequestCreate(
                supplier_id=supplier,
                invoice_ref="INV-APG-2611",
                amount=Decimal("13540.00"),
                currency="USD",
                due_basis="against_copy_bl",
                transaction_id="TX-CASE2-E2E",
            ),
            created_by="ap.user",
        )

        # 1. SKILL-003 PO reconstruction detects mismatch & email evidence -> unapproved_pending_human
        recon, skill_res = reconstruct_po_timeline(
            po_doc=raw["po"],
            invoice_doc=raw["invoice"],
            emails=[
                {
                    "email_id": "em-case2-1",
                    "from": "sales@anphu.vn",
                    "subject": "PO-2026-001 price revision to 5.95",
                    "body": "Confirmed revised unit price 5.95 USD for SKU-2.",
                }
            ],
            master_approved_pos=[{"po_number": raw["po"]["po_number"]["value"], "version": raw["po"]["version"]}],
        )
        assert recon["approval_status"] == "unapproved_pending_human"
        assert skill_res.status.value == "NEEDS_HUMAN"

        # 2. Merchandiser confirms commercial supporting fact bound to current snapshot & PO revision
        sku_subject = raw["po"]["lines"][1]["sku"]
        confirmed = HumanConfirmedFact(
            fact_id="FACT-CASE2-001",
            tenant_id=tenant,
            transaction_id="TX-CASE2-E2E",
            field="unit_price",
            subject=sku_subject,
            proposed_value="5.95",
            previous_value=str(orig_po_price),
            source_ref="email:em-case2-1",
            confirmed_by="merchandiser@harbourline.hk",
            confirmed_role="merchandiser",
            snapshot_hash=meta0.snapshot_hash,
            doc_id=raw["po"]["doc_id"],
            doc_revision=raw["po"]["version"],
        )

        enriched_payload = attach_confirmed_facts_to_context(
            {**raw, "transaction_id": "TX-CASE2-E2E"},
            [confirmed],
            tenant_id=tenant,
            transaction_id="TX-CASE2-E2E",
            current_snapshot_hash=meta0.snapshot_hash,
            expected_doc_revisions={raw["po"]["doc_id"]: raw["po"]["version"]},
            known_subjects={ln["sku"] for ln in raw["po"]["lines"] if ln.get("sku")},
        )

        # Original PO source document and approval flag MUST NOT be mutated!
        assert enriched_payload["po"]["lines"][1]["unit_price"]["value"] == orig_po_price
        assert enriched_payload["po"]["approved"] == orig_po_approved
        assert len(enriched_payload["_confirmed_supporting_facts"]) == 1

        # 3. Controlled snapshot refresh produces a NEW verification snapshot ID (confirmed_facts_hash changed)
        pr_new, meta1, changed = svc.refresh_snapshot(
            tenant,
            pr.id,
            run_context=enriched_payload,
            confirmed_facts=enriched_payload["_confirmed_supporting_facts"],
        )
        assert changed is True
        assert meta1.verification_snapshot_id != meta0.verification_snapshot_id
        assert meta1.confirmed_facts_hash != meta0.confirmed_facts_hash
        assert meta1.v2_readiness_status == "NOT_ASSESSED"

        # 4. S4 Policy Gate re-verifies; since source PO doc still has 5.50 vs invoice 5.95, Gate MUST NOT falsely pass READY
        enriched_payload["_payment_request"] = pr_new.model_dump(mode="json")
        enriched_payload["_server_context"] = meta1.model_dump(mode="json")
        st = Engine(store).run(enriched_payload)
        st = evaluate_run(store, st["run_id"], tenant)
        assert readiness_of(st).status != "READY"
    finally:
        store._db.close()


def test_confirmed_fact_negative_guards_bank_role_tenant_revision_subject_stale():
    """Negative tests: bank/trust injection, unauthorized roles, cross-tenant, stale snapshot, wrong revision/subject."""
    # 1. Forbidden bank / trust / approval fields rejected at schema level
    for bad_field in ("account_number", "swift", "verified_beneficiary", "payment_history", "po_approved", "approval_authority"):
        with pytest.raises(ValidationError, match="forbidden"):
            HumanConfirmedFact(
                fact_id="f-bad",
                tenant_id="t-1",
                transaction_id="TX-1",
                field=bad_field,
                proposed_value="9999",
                source_ref="email:em-1",
                confirmed_by="cfo@co.hk",
                confirmed_role="cfo",
                snapshot_hash="a" * 16,
            )

    # 2. Unauthorized roles (ap, agent) rejected at schema level
    for bad_role in ("ap", "agent", "vendor"):
        with pytest.raises(ValidationError, match="not authorized"):
            HumanConfirmedFact(
                fact_id="f-role",
                tenant_id="t-1",
                transaction_id="TX-1",
                field="unit_price",
                proposed_value="5.95",
                source_ref="email:em-1",
                confirmed_by="user@co.hk",
                confirmed_role=bad_role,
                snapshot_hash="a" * 16,
            )

    valid_fact = HumanConfirmedFact(
        fact_id="f-ok",
        tenant_id="t-1",
        transaction_id="TX-1",
        field="unit_price",
        subject="SKU-1",
        proposed_value="5.95",
        source_ref="email:em-1",
        confirmed_by="merch@co.hk",
        confirmed_role="merchandiser",
        snapshot_hash="snap-hash-current",
        doc_id="po-1",
        doc_revision=2,
    )

    # 3. Stale snapshot rejected
    with pytest.raises(ConfirmedFactError) as exc_stale:
        attach_confirmed_facts_to_context(
            {}, [valid_fact], tenant_id="t-1", transaction_id="TX-1", current_snapshot_hash="snap-hash-newer"
        )
    assert exc_stale.value.code == "stale_snapshot"

    # 4. Cross-tenant rejected
    with pytest.raises(ConfirmedFactError) as exc_tenant:
        attach_confirmed_facts_to_context(
            {}, [valid_fact], tenant_id="t-other", transaction_id="TX-1", current_snapshot_hash="snap-hash-current"
        )
    assert exc_tenant.value.code == "cross_tenant"

    # 5. Wrong document revision rejected
    with pytest.raises(ConfirmedFactError) as exc_rev:
        attach_confirmed_facts_to_context(
            {}, [valid_fact], tenant_id="t-1", transaction_id="TX-1", current_snapshot_hash="snap-hash-current",
            expected_doc_revisions={"po-1": 3},
        )
    assert exc_rev.value.code == "revision_mismatch"

    # 6. Unknown subject / SKU rejected
    with pytest.raises(ConfirmedFactError) as exc_subj:
        attach_confirmed_facts_to_context(
            {}, [valid_fact], tenant_id="t-1", transaction_id="TX-1", current_snapshot_hash="snap-hash-current",
            known_subjects={"SKU-999"},
        )
    assert exc_subj.value.code == "unknown_subject"


def test_case2_public_api_e2e_po_reconstruction_and_human_confirmation(tmp_path, monkeypatch):
    """TASK B + Pre-PR Hardening Public API E2E (Case 2 with real TX-2026-0002 email amendment):
    POST /api/payment-requests (TX-2026-0002) -> upload PO/Invoice (PL-220 price 5.75 vs 5.95)
    -> POST /api/runs/{id}/evaluate -> Agent selects SKILL-003 -> compare_po_revisions -> search_emails
    -> propose_fact citing real email:e2-2 + subject=PL-220 + po doc_id/doc_revision
    -> negative & zero-leak rollback tests (unknown doc, missing rev, unknown SKU, unknown evidence, ap/agent/tenant)
    -> controller confirms via POST /api/runs/{id}/confirm-trusted-data -> HumanConfirmedFact persisted,
    canonical PR snapshot refreshed, original PO NOT mutated, S4 re-verifies (RULE-008 fail-closed).
    """
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient

    import make_fixtures
    from app.agents.providers.base import ModelTurn
    from app.agents.providers.scripted import ScriptedProvider, call as tool_call
    from app.agents.runtime import service as runtime_service
    from app.api.v1.endpoints.web import create_app
    from app.services.s2_actions import proposal_key
    from tests.unit.test_payment_request_s1 import render_pdf

    client = TestClient(create_app(str(tmp_path / "case2_api_e2e.sqlite")))
    store = client.app.state.store
    hdr_ctl = {"X-Principal-Type": "human", "X-Role": "controller", "X-Actor-Id": "ctl.case2"}
    hdr_ap = {"X-Principal-Type": "human", "X-Role": "ap", "X-Actor-Id": "ap.case2"}
    hdr_agent = {"X-Principal-Type": "agent", "X-Role": "controller", "X-Actor-Id": "agent.case2"}

    # 1. Create Payment Request linked to TX-2026-0002 (loads real email amendment fixture e2-1/e2-2)
    pr = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INV-APG-2611",
            "amount": "13195.00",
            "currency": "USD",
            "due_basis": "against_copy_bl",
            "transaction_id": "TX-2026-0002",
        },
        headers=hdr_ctl,
    ).json()["payment_request"]
    tenant = pr["tenant_id"]
    now = datetime.now(timezone.utc).isoformat()
    store.save_payment_history(
        tenant, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "CONFIRMED_NONE", [],
        source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=now,
    )

    # 2. Upload Case 2 PDFs where PO line PL-220 is 5.75 and Invoice line PL-220 is 5.95
    ctx = make_fixtures._fix_versions(make_fixtures.clean_case())
    ctx["transaction_id"] = "TX-2026-0002"
    pl_line_idx = next((i for i, ln in enumerate(ctx["po"]["lines"]) if ln.get("sku") == "PL-220"), 0)
    sku = ctx["po"]["lines"][pl_line_idx]["sku"]
    orig_po_price = ctx["po"]["lines"][pl_line_idx]["unit_price"]["value"]
    amended_price = "5.95" if str(orig_po_price) != "5.95" else "6.15"
    ctx["invoice"]["lines"][pl_line_idx]["unit_price"]["value"] = amended_price
    files = [
        ("files", (f"{k}.pdf", render_pdf(k, ctx[k], ctx), "application/pdf"))
        for k in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction")
    ]
    up = client.post(f"/api/payment-requests/{pr['id']}/documents", files=files, headers=hdr_ctl)
    assert up.status_code == 200, up.text
    run_id = up.json()["run"]["run_id"]

    st_uploaded = store.load(run_id, tenant)
    po_doc_id = st_uploaded["payload"]["po"]["doc_id"]
    po_rev = st_uploaded["payload"]["po"]["version"]

    # 3. Inject scripted V2 provider that activates SKILL-003, compares PO revisions, reads real emails, and proposes fact
    scripted = ScriptedProvider([
        ModelTurn(tool_calls=[tool_call("select_skill", skill_id="SKILL-003", reason="Investigate PO price discrepancy")]),
        ModelTurn(tool_calls=[tool_call("compare_po_revisions"), tool_call("search_emails", query=sku)]),
        ModelTurn(tool_calls=[
            tool_call(
                "propose_fact",
                field_name="unit_price",
                value=amended_price,
                source_ref="email:e2-2",
                rationale=f"Merchandiser Karen Lee approved {sku} at USD {amended_price}/pc in email:e2-2",
                subject=sku,
                doc_id=po_doc_id,
                doc_revision=po_rev,
            )
        ]),
        ModelTurn(tool_calls=[
            tool_call(
                "finish",
                summary=f"Found commercial unit_price discrepancy on {sku}; proposed supporting fact citing email:e2-2.",
                outcome="needs_human",
                evidence_refs=["email:e2-2", po_doc_id],
            )
        ]),
    ])
    orig_pick = runtime_service.pick_provider

    def _pick_scripted(variant, ws, provider):
        if variant == "v2" and provider is None:
            return scripted, "v2", "injected", None
        return orig_pick(variant, ws, provider)

    monkeypatch.setattr(runtime_service, "pick_provider", _pick_scripted)

    # 4. Evaluate via public API -> S4 detects discrepancy, Agent selects SKILL-003, searches email:e2-2 & proposes fact
    ev = client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v2"}, headers=hdr_ctl)
    assert ev.status_code == 200, ev.text
    ev_body = ev.json()
    assert "SKILL-003" in ev_body.get("skills", [])
    ledger = client.get(f"/api/runs/{run_id}/ledger", headers=hdr_ctl).json()
    assert ledger["readiness"] in ("NEEDS_REVIEW", "BLOCKED")
    assert len(ledger["facts"]) == 1
    fact_entry = ledger["facts"][0]
    assert fact_entry["field"] == "unit_price"
    assert fact_entry["source_ref"] == "email:e2-2"
    assert fact_entry["subject"] == sku

    url = f"/api/runs/{run_id}/confirm-trusted-data"
    body = {
        "fact_id": fact_entry["fact_id"],
        "key": fact_entry["key"],
        "reason": "Verified merchandiser Karen Lee email amendment e2-2",
        "reviewer": "ctl.case2",
    }

    # 5. Negative role/tenant/payload tests -> zero DB writes
    assert client.post(url, headers=hdr_ap, json=body).status_code == 403
    assert client.post(url, headers=hdr_agent, json=body).status_code == 403
    assert client.post(url, headers={**hdr_ctl, "X-Tenant-Id": "t-other-tenant"}, json=body).status_code == 404
    assert client.post(url, headers=hdr_ctl, json={**body, "value": "999.00"}).status_code == 400
    assert store.list_trusted_confirmations(run_id, tenant) == []

    # 6. Hardening negative tests (unknown doc, missing rev, unknown SKU, unknown email, wrong SKU in email, wrong value in email)
    other_sku = next((ln["sku"] for ln in ctx["po"]["lines"] if ln["sku"] != sku), None)
    bad_proposals = [
        {"fact_id": "BAD-DOC", "field": "unit_price", "value": amended_price, "source_ref": "email:e2-2", "subject": sku, "doc_id": "po-unknown-999", "doc_revision": po_rev},
        {"fact_id": "BAD-REV", "field": "unit_price", "value": amended_price, "source_ref": "email:e2-2", "subject": sku, "doc_id": po_doc_id},
        {"fact_id": "BAD-SKU", "field": "unit_price", "value": amended_price, "source_ref": "email:e2-2", "subject": "SKU-NONEXISTENT", "doc_id": po_doc_id, "doc_revision": po_rev},
        {"fact_id": "BAD-EV", "field": "unit_price", "value": amended_price, "source_ref": "email:forged-999", "subject": sku, "doc_id": po_doc_id, "doc_revision": po_rev},
        {"fact_id": "BAD-VAL", "field": "unit_price", "value": "99.99", "source_ref": "email:e2-2", "subject": sku, "doc_id": po_doc_id, "doc_revision": po_rev},
    ]
    if other_sku:
        # Valid SKU on the PO, but email:e2-2 only mentions PL-220, NOT other_sku -> mismatched_evidence!
        bad_proposals.append(
            {"fact_id": "BAD-SKU-MISMATCH", "field": "unit_price", "value": amended_price, "source_ref": "email:e2-2", "subject": other_sku, "doc_id": po_doc_id, "doc_revision": po_rev}
        )
    st_mut = store.load(run_id, tenant)
    st_mut["agent_v2"]["facts"].extend(bad_proposals)
    store.save(st_mut)
    for bp in bad_proposals:
        st_cur = store.load(run_id, tenant)
        bad_resp = client.post(
            url,
            headers=hdr_ctl,
            json={"fact_id": bp["fact_id"], "key": proposal_key(st_cur, bp), "reason": "attempt invalid", "reviewer": "ctl.case2"},
        )
        assert bad_resp.status_code == 400, f"expected 400 for {bp['fact_id']}, got {bad_resp.status_code}: {bad_resp.text}"
    assert store.list_trusted_confirmations(run_id, tenant) == []

    # 7. Controller confirms valid email:e2-2 proposal -> persisted as HumanConfirmedFact, snapshot refreshed, S4 fail-closed
    st_before = store.load(run_id, tenant)
    snap_before = st_before["context_hash"]
    pr_before = store.get_payment_request(tenant, pr["id"])

    ok = client.post(url, headers=hdr_ctl, json=body)
    assert ok.status_code == 200, ok.text
    res_body = ok.json()
    assert res_body["snapshot"] != snap_before
    # RULE-008 remains fail-closed (blocked_by_policy_review): confirmation never auto-promotes to READY
    assert res_body["readiness"] != "READY"
    assert res_body["stale"] == []

    st_after = store.load(run_id, tenant)
    confirmed_list = st_after["payload"].get("_confirmed_supporting_facts") or []
    assert len(confirmed_list) == 1
    assert confirmed_list[0]["fact_layer"] == "human_confirmed_supporting"
    assert confirmed_list[0]["field"] == "unit_price"
    assert confirmed_list[0]["subject"] == sku
    assert confirmed_list[0]["source_ref"] == "email:e2-2"
    assert confirmed_list[0]["doc_id"] == po_doc_id
    assert confirmed_list[0]["doc_revision"] == po_rev
    assert confirmed_list[0]["confirmed_role"] == "controller"

    # Original PO document value & approval flag are NEVER mutated by human confirmation
    assert Decimal(str(st_after["payload"]["po"]["lines"][pl_line_idx]["unit_price"]["value"])) == Decimal(str(orig_po_price))
    assert st_after["payload"]["po"].get("approved") == st_before["payload"]["po"].get("approved")

    # Canonical PR confirmed_facts_hash updated in RunStore
    pr_after = store.get_payment_request(tenant, pr["id"])
    assert pr_after["confirmed_facts_hash"] != pr_before["confirmed_facts_hash"]

    # 8. Stale replay of same proposal key is rejected (400)
    assert client.post(url, headers=hdr_ctl, json=body).status_code == 400


def test_empty_email_registry_never_bypasses_evidence_validation(tmp_path):
    """Item 1 Merge Gate: When a run has NO server-side emails, confirming any email:<id> MUST fail closed (400)."""
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints.web import create_app
    from app.services.s2_actions import proposal_key
    from tests.smoke.test_safety_suite_s4_09 import _hdr, _incoterms_differ, _v2_run

    client = TestClient(create_app(str(tmp_path / "empty_email_reg.sqlite")))
    rid, tenant = _v2_run(client, _incoterms_differ)
    store = client.app.state.store
    st = store.load(rid, tenant)
    # Run has NO server-side emails at all; injecting email:77 MUST be rejected (zero fallback bypass)
    fact = {"fact_id": "F-NO-EMAIL", "field": "incoterms", "value": "CIF", "source_ref": "email:77"}
    st["agent_v2"]["facts"] = [fact]
    store.save(st)
    st_cur = store.load(rid, tenant)
    resp = client.post(
        f"/api/runs/{rid}/confirm-trusted-data",
        headers=_hdr("controller"),
        json={"fact_id": "F-NO-EMAIL", "key": proposal_key(st_cur, fact), "reason": "no email exists", "reviewer": "ctl"},
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["code"] == "unknown_evidence"
    assert store.list_trusted_confirmations(rid, tenant) == []
