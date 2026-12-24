"""S1-03 Server Context Builder (BRD v1.3 §6.2, §8.4, §9, §25.1).

Builds a verified transaction context strictly from server-side trusted sources:
* Verified Supplier Master & PO Approval Register (``load_master``)
* Policy / CheckConfig profile (server-side)
* Payment History snapshot (``RunStore``, scoped by tenant, supplier, invoice, currency;
  explicit ``UNKNOWN`` vs ``CONFIRMED_NONE`` vs ``RECORDED``)

Never trusts client-supplied approval flags, master data, payment history, or policy.
Detects stale context whenever documents, server master, policy, or payment history
change after a Payment Request was created.

S1 does NOT compute V2 ``READY``: ``v2_readiness_status`` remains ``NOT_ASSESSED``
until S4 Policy Gate evaluates all mandatory obligations (including OBL-PR, OBL-AMT).
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.documents.normalization.assemble import load_master
from app.domain.ports import PaymentRepositoryProtocol as RunStore
from app.domain.trust_boundary import ClientTransactionSubmission
from app.engines.normalize import name_similarity, norm_code
from app.schemas.v2_contracts import (
    PaymentHistoryEntry,
    PaymentHistorySnapshot,
    PaymentHistoryStatus,
    PaymentRequest,
    PaymentRequestAlignment,
    ServerContextMetadata,
)


def _canonical_hash(data: Any) -> str:
    raw = json.dumps(data, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_documents_hash(ctx: dict[str, Any] | None) -> str | None:
    if not ctx:
        return None
    doc_slice = {
        k: ctx.get(k)
        for k in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction", "supporting_docs")
        if ctx.get(k) is not None
    }
    emails = ctx.get("_emails")
    if isinstance(emails, list) and emails:
        doc_slice["_emails_hashes"] = sorted(
            str(e.get("content_sha256") or _canonical_hash(e))
            for e in emails
            if isinstance(e, dict)
        )
    return _canonical_hash(doc_slice) if doc_slice else None


def compute_master_hash(master: dict[str, Any], supplier_id: str | None) -> str:
    sup = next((s for s in master.get("suppliers", []) if s.get("supplier_id") == supplier_id), None)
    approved_pos = [
        p for p in master.get("approved_pos", []) if not supplier_id or p.get("supplier_id") == supplier_id
    ]
    changes = [
        c for c in master.get("beneficiary_changes", []) if not supplier_id or c.get("supplier_id") == supplier_id
    ]
    return _canonical_hash({"supplier": sup, "approved_pos": approved_pos, "beneficiary_changes": changes})


def compute_policy_hash(master: dict[str, Any]) -> str:
    return _canonical_hash(master.get("config") or {})


def load_payment_history_snapshot(
    store: RunStore,
    tenant_id: str,
    supplier_id: str | None,
    invoice_ref: str | None,
    currency: str | None,
) -> PaymentHistorySnapshot:
    """Load server-side payment history; missing record explicitly returns UNKNOWN (never 0)."""
    sup = (supplier_id or "").strip()
    ref = (invoice_ref or "").strip()
    curr = (currency or "").strip().upper()
    if not (sup and ref and curr):
        return PaymentHistorySnapshot(
            tenant_id=tenant_id,
            supplier_id=sup,
            invoice_ref=ref,
            currency=curr,
            status=PaymentHistoryStatus.UNKNOWN,
            entries=[],
        )
    rec = store.get_payment_history_record(tenant_id, sup, ref, curr)
    if rec is None:
        return PaymentHistorySnapshot(
            tenant_id=tenant_id,
            supplier_id=sup,
            invoice_ref=ref,
            currency=curr,
            status=PaymentHistoryStatus.UNKNOWN,
            entries=[],
        )
    entries = [PaymentHistoryEntry.model_validate(e) for e in rec.get("entries", [])]
    status = PaymentHistoryStatus(rec["status"])
    return PaymentHistorySnapshot(
        tenant_id=tenant_id,
        supplier_id=sup,
        invoice_ref=ref,
        currency=curr,
        status=status,
        entries=entries,
        source=rec.get("source"),
        confirmed_by=rec.get("confirmed_by"),
        confirmed_at=rec.get("confirmed_at"),
    )


def compute_history_hash(snapshot: PaymentHistorySnapshot) -> str:
    return _canonical_hash(snapshot.model_dump(mode="json"))


def compute_duplicate_context_hash(
    store: RunStore,
    tenant_id: str,
    supplier_id: str | None,
    invoice_ref: str | None,
    *,
    exclude_pr_id: str | None = None,
) -> str:
    """Canonical hash of competing Payment Requests for (tenant, supplier, norm(invoice_ref))."""
    sup = (supplier_id or "").strip()
    ref = (invoice_ref or "").strip()
    if not (sup and ref):
        return _canonical_hash([])
    rows = store.find_payment_requests(tenant_id, sup, ref)
    summary = sorted(
        [
            {
                "id": r.get("id"),
                "transaction_id": r.get("transaction_id"),
                "amount": str(r.get("amount")),
                "currency": str(r.get("currency") or "").upper(),
                "due_basis": r.get("due_basis"),
            }
            for r in rows
            if not exclude_pr_id or r.get("id") != exclude_pr_id
        ],
        key=lambda x: str(x.get("id") or ""),
    )
    return _canonical_hash(summary)


def compute_pr_financial_hash(pr: PaymentRequest | None) -> str | None:
    if pr is None:
        return None
    return _canonical_hash(
        {
            "id": pr.id,
            "tenant_id": pr.tenant_id,
            "supplier_id": pr.supplier_id,
            "invoice_ref": pr.invoice_ref,
            "amount": str(pr.amount),
            "currency": pr.currency.upper(),
            "due_basis": pr.due_basis,
        }
    )


def compute_confirmed_facts_hash(confirmed_facts: list[dict[str, Any]] | None) -> str:
    active = sorted(
        [
            {
                "fact_id": f.get("fact_id"),
                "field": f.get("field"),
                "subject": f.get("subject"),
                "proposed_value": str(f.get("proposed_value")),
                "source_ref": f.get("source_ref"),
                "confirmed_by": f.get("confirmed_by"),
                "confirmed_role": f.get("confirmed_role"),
                "doc_revision": f.get("doc_revision"),
            }
            for f in (confirmed_facts or [])
            if isinstance(f, dict) and f.get("status", "active") == "active"
        ],
        key=lambda x: str(x.get("fact_id") or ""),
    )
    return _canonical_hash(active)


def detect_stale_reasons(
    pr: PaymentRequest | None,
    *,
    master_hash: str,
    policy_hash: str,
    history_hash: str,
    documents_hash: str | None = None,
    duplicate_context_hash: str | None = None,
    confirmed_facts_hash: str | None = None,
) -> list[str]:
    if pr is None:
        return []
    reasons: list[str] = []
    if pr.documents_hash and documents_hash and pr.documents_hash != documents_hash:
        reasons.append("documents_changed")
    if pr.master_hash and pr.master_hash != master_hash:
        reasons.append("master_changed")
    if pr.policy_hash and pr.policy_hash != policy_hash:
        reasons.append("policy_changed")
    if pr.history_hash and pr.history_hash != history_hash:
        reasons.append("payment_history_changed")
    if pr.duplicate_context_hash and duplicate_context_hash and pr.duplicate_context_hash != duplicate_context_hash:
        reasons.append("duplicate_context_changed")
    if pr.confirmed_facts_hash and confirmed_facts_hash and pr.confirmed_facts_hash != confirmed_facts_hash:
        reasons.append("confirmed_facts_changed")
    return reasons


def _extract_sourced(doc: dict[str, Any] | None, key: str) -> Any:
    if not isinstance(doc, dict):
        return None
    raw = doc.get(key)
    if isinstance(raw, dict):
        return raw.get("value")
    return raw


def _to_decimal(val: Any) -> Decimal | None:
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val).strip())
    except (InvalidOperation, ValueError):
        return None


def assess_payment_request_alignment(
    pr: PaymentRequest,
    ctx: dict[str, Any] | None,
    history: PaymentHistorySnapshot,
) -> PaymentRequestAlignment:
    """Compute deterministic alignment facts between PaymentRequest, docs, and Payment History.

    Provided as structured input to S4 Policy Gate (OBL-PR / OBL-AMT). Does NOT
    compute V2 READY.
    """
    inv = (ctx or {}).get("invoice") if isinstance(ctx, dict) else None
    inv_total = _to_decimal(_extract_sourced(inv, "total"))
    inv_curr_raw = _extract_sourced(inv, "currency")
    inv_curr = str(inv_curr_raw).strip().upper() if inv_curr_raw else None
    inv_no_raw = _extract_sourced(inv, "invoice_number")
    inv_no = str(inv_no_raw).strip() if inv_no_raw else None
    assembled_sup = (ctx or {}).get("supplier_id") if isinstance(ctx, dict) else None

    amount_matches = (pr.amount == inv_total) if inv_total is not None else None
    currency_matches = (pr.currency.upper() == inv_curr) if inv_curr is not None else None
    supplier_matches = (pr.supplier_id == assembled_sup) if assembled_sup is not None else None
    invoice_ref_matches = (norm_code(pr.invoice_ref) == norm_code(inv_no)) if inv_no is not None else None

    mismatches: list[str] = []
    if amount_matches is False:
        mismatches.append("pr_amount_mismatch")
    if currency_matches is False:
        mismatches.append("pr_currency_mismatch")
    if supplier_matches is False:
        mismatches.append("pr_supplier_mismatch")
    if invoice_ref_matches is False:
        mismatches.append("pr_invoice_ref_mismatch")
    if history.status == PaymentHistoryStatus.UNKNOWN:
        mismatches.append("payment_history_unknown")

    return PaymentRequestAlignment(
        pr_amount=pr.amount,
        invoice_total=inv_total,
        amount_matches_invoice=amount_matches,
        pr_currency=pr.currency,
        invoice_currency=inv_curr,
        currency_matches_invoice=currency_matches,
        pr_supplier_id=pr.supplier_id,
        assembled_supplier_id=assembled_sup,
        supplier_matches=supplier_matches,
        pr_invoice_ref=pr.invoice_ref,
        invoice_number=inv_no,
        invoice_ref_matches=invoice_ref_matches,
        due_basis=pr.due_basis,
        payment_history_status=history.status,
        mismatches=mismatches,
    )


class ServerContextBuilder:
    """Hydrates untrusted client submissions with server-side trusted data."""

    def __init__(self, store: RunStore, master_dir: Path | None = None) -> None:
        self.store = store
        self.master_dir = master_dir

    def build_from_client_submission(
        self,
        tenant_id: str,
        submission: ClientTransactionSubmission,
        *,
        payment_request: PaymentRequest | None = None,
    ) -> tuple[dict[str, Any], ServerContextMetadata]:
        """Return (V1/V2-compatible context dict, ServerContextMetadata)."""
        master = load_master(tenant_id, self.master_dir)
        raw = submission.model_dump(mode="json", exclude_none=True)
        raw.pop("payment_request_id", None)
        raw["tenant_id"] = tenant_id

        # 1. Hydrate PO approval strictly from server PO Approval Register
        po = raw.get("po")
        approved_rec = None
        if isinstance(po, dict):
            po["tenant_id"] = tenant_id
            pon = norm_code((po.get("po_number") or {}).get("value"))
            ver = int(po.get("version") or 1)
            for rec in master.get("approved_pos", []):
                if norm_code(rec.get("po_number")) == pon and int(rec.get("version", 1)) == ver:
                    approved_rec = rec
                    break
            po["approved"] = approved_rec is not None
            if approved_rec:
                po["approved_by"] = approved_rec.get("approved_by")
                po["supplier_id"] = approved_rec.get("supplier_id")

        # 2. Resolve supplier_id strictly from server approval register / master
        supplier_id = (
            (approved_rec.get("supplier_id") if approved_rec else None)
            or (payment_request.supplier_id if payment_request else None)
            or submission.supplier_id
        )
        sup = next((s for s in master.get("suppliers", []) if s.get("supplier_id") == supplier_id), None)
        if sup is None:
            names: list[str] = []
            pi_name = ((raw.get("payment_instruction") or {}).get("beneficiary_name") or {}).get("value")
            if pi_name:
                names.append(str(pi_name))
            for s in master.get("suppliers", []):
                if any(name_similarity(n, a) == 1.0 for n in names for a in s.get("names", [])):
                    sup = s
                    supplier_id = s.get("supplier_id")
                    break

        raw["supplier_id"] = supplier_id
        if sup and sup.get("verified_beneficiary"):
            raw["verified_beneficiary"] = sup["verified_beneficiary"]

        raw["beneficiary_changes"] = [
            c for c in master.get("beneficiary_changes", []) if c.get("supplier_id") == supplier_id
        ]
        terms = (approved_rec or {}).get("payment_terms") or (sup or {}).get("payment_terms")
        if terms:
            raw["payment_terms"] = terms
        if master.get("config"):
            raw["config"] = master["config"]

        # 3. Load server-side payment history (tenant, supplier, invoice, currency)
        inv_ref = (
            (payment_request.invoice_ref if payment_request else None)
            or _extract_sourced(raw.get("invoice"), "invoice_number")
        )
        curr = (
            (payment_request.currency if payment_request else None)
            or _extract_sourced(raw.get("invoice"), "currency")
        )
        history_sup = payment_request.supplier_id if payment_request else supplier_id
        history_snap = load_payment_history_snapshot(self.store, tenant_id, history_sup, inv_ref, curr)

        # 4. Compute server trust hashes, alignment facts, and stale detection
        docs_hash = compute_documents_hash(raw)
        master_hash = compute_master_hash(master, history_sup)
        policy_hash = compute_policy_hash(master)
        history_hash = compute_history_hash(history_snap)
        stale_reasons = detect_stale_reasons(
            payment_request,
            master_hash=master_hash,
            policy_hash=policy_hash,
            history_hash=history_hash,
            documents_hash=docs_hash,
        )
        alignment = (
            assess_payment_request_alignment(payment_request, raw, history_snap)
            if payment_request is not None
            else None
        )
        snapshot_hash = _canonical_hash(
            {
                "documents_hash": docs_hash,
                "master_hash": master_hash,
                "policy_hash": policy_hash,
                "history_hash": history_hash,
            }
        )

        meta = ServerContextMetadata(
            payment_request_id=payment_request.id if payment_request else submission.payment_request_id,
            documents_hash=docs_hash,
            master_hash=master_hash,
            policy_hash=policy_hash,
            history_hash=history_hash,
            snapshot_hash=snapshot_hash,
            v2_readiness_status="NOT_ASSESSED",
            payment_request=payment_request,
            payment_history=history_snap,
            pr_alignment=alignment,
            stale=bool(stale_reasons),
            stale_reasons=stale_reasons,
        )
        if payment_request is not None:
            raw["_payment_request"] = payment_request.model_dump(mode="json")
            raw["_server_context"] = meta.model_dump(mode="json")
        return raw, meta

    def inspect_payment_request_context(
        self,
        tenant_id: str,
        pr: PaymentRequest,
        *,
        run_context: dict[str, Any] | None = None,
        confirmed_facts: list[dict[str, Any]] | None = None,
    ) -> ServerContextMetadata:
        """Compute live server metadata, canonical VerificationSnapshot ID, and stale state."""
        master = load_master(tenant_id, self.master_dir)
        history_snap = load_payment_history_snapshot(
            self.store, tenant_id, pr.supplier_id, pr.invoice_ref, pr.currency
        )
        docs_hash = compute_documents_hash(run_context) if run_context else pr.documents_hash
        master_hash = compute_master_hash(master, pr.supplier_id)
        policy_hash = compute_policy_hash(master)
        history_hash = compute_history_hash(history_snap)
        dup_hash = compute_duplicate_context_hash(
            self.store, tenant_id, pr.supplier_id, pr.invoice_ref, exclude_pr_id=pr.id
        )
        facts_list = confirmed_facts if confirmed_facts is not None else (
            (run_context or {}).get("_confirmed_supporting_facts") if isinstance(run_context, dict) else None
        )
        facts_hash = compute_confirmed_facts_hash(facts_list)
        stale_reasons = detect_stale_reasons(
            pr,
            master_hash=master_hash,
            policy_hash=policy_hash,
            history_hash=history_hash,
            documents_hash=docs_hash,
            duplicate_context_hash=dup_hash,
            confirmed_facts_hash=facts_hash,
        )
        alignment = assess_payment_request_alignment(pr, run_context, history_snap)
        snapshot_hash = _canonical_hash(
            {
                "snapshot_schema_version": "v2.1",
                "pr_financial_hash": compute_pr_financial_hash(pr),
                "documents_hash": docs_hash,
                "master_hash": master_hash,
                "policy_hash": policy_hash,
                "history_hash": history_hash,
                "duplicate_context_hash": dup_hash,
                "confirmed_facts_hash": facts_hash,
            }
        )
        return ServerContextMetadata(
            payment_request_id=pr.id,
            documents_hash=docs_hash,
            master_hash=master_hash,
            policy_hash=policy_hash,
            history_hash=history_hash,
            duplicate_context_hash=dup_hash,
            confirmed_facts_hash=facts_hash,
            snapshot_schema_version="v2.1",
            verification_snapshot_id=f"sha256:{snapshot_hash}",
            snapshot_hash=snapshot_hash,
            v2_readiness_status="NOT_ASSESSED",
            payment_request=pr,
            payment_history=history_snap,
            pr_alignment=alignment,
            stale=bool(stale_reasons),
            stale_reasons=stale_reasons,
        )
