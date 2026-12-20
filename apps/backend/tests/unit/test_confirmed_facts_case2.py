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
