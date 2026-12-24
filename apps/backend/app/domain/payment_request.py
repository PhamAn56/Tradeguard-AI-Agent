"""S1-03 Payment Request Domain Service (BRD v1.3 §6.1, §8.4, §25.1).

Wraps ``RunStore`` to provide:
* Idempotent, tenant-isolated creation of ``PaymentRequest`` control units
  (raises ``IdempotencyConflictError`` when the same idempotency key is reused
  with a different payload).
* Server-side resolution of ``beneficiary_ref`` and trust hashes (documents/master/policy/history).
* Linking uploaded document batches and verification runs to a Payment Request.
* Server-side Payment History management scoped by ``(tenant_id, supplier_id, invoice_ref, currency)``
  with explicit tri-state (``UNKNOWN`` vs ``CONFIRMED_NONE`` vs ``RECORDED``) for S4 OBL-AMT / RULE-036.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.documents.normalization.assemble import load_master
from app.domain.context_builder import (
    ServerContextBuilder,
    compute_confirmed_facts_hash,
    compute_duplicate_context_hash,
    compute_history_hash,
    compute_master_hash,
    compute_policy_hash,
    load_payment_history_snapshot,
)
from app.domain.ports import PaymentRepositoryProtocol as RunStore
from app.schemas.v2_contracts import (
    PaymentHistoryEntry,
    PaymentHistorySnapshot,
    PaymentHistoryStatus,
    PaymentRequest,
    PaymentRequestCreate,
    ServerContextMetadata,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class IdempotencyConflictError(ValueError):
    """Raised when an idempotency_key is reused with a different PaymentRequest payload."""

    def __init__(self, message: str, *, code: str = "idempotency_conflict") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _request_fingerprint(req: PaymentRequestCreate) -> tuple[str, str, str, str, str, str | None]:
    return (
        req.supplier_id.strip(),
        req.invoice_ref.strip(),
        str(req.amount.normalize()),
        req.currency.strip().upper(),
        req.due_basis.strip(),
        req.transaction_id.strip() if req.transaction_id else None,
    )


def _pr_fingerprint(pr: PaymentRequest) -> tuple[str, str, str, str, str, str | None]:
    return (
        pr.supplier_id.strip(),
        pr.invoice_ref.strip(),
        str(pr.amount.normalize()),
        pr.currency.strip().upper(),
        pr.due_basis.strip(),
        pr.transaction_id.strip() if pr.transaction_id else None,
    )


def _is_unique_violation(exc: BaseException) -> bool:
    """Return True for SQLite or PostgreSQL unique/integrity constraint violations."""
    name = type(exc).__name__
    msg = str(exc).lower()
    if name in ("IntegrityError", "UniqueViolation"):
        return True
    return "unique constraint" in msg or "duplicate key value violates unique constraint" in msg


class PaymentRequestService:
    """Tenant-isolated Payment Request lifecycle & payment history persistence."""

    def __init__(self, store: RunStore, master_dir: Path | None = None) -> None:
        self.store = store
        self.master_dir = master_dir
        self.context_builder = ServerContextBuilder(store, master_dir=master_dir)

    def create(
        self,
        tenant_id: str,
        req: PaymentRequestCreate,
        *,
        created_by: str,
    ) -> tuple[PaymentRequest, ServerContextMetadata, bool]:
        """Create a PaymentRequest idempotently; returns (pr, meta, deduplicated)."""
        if self.store.idempotency_index_error:
            raise RuntimeError(self.store.idempotency_index_error)
        with self.store._lock:
            if req.idempotency_key:
                existing = self.store.find_payment_request_by_idempotency(tenant_id, req.idempotency_key)
                if existing is not None:
                    pr = PaymentRequest.model_validate(existing)
                    if _pr_fingerprint(pr) != _request_fingerprint(req):
                        raise IdempotencyConflictError(
                            f"idempotency_key '{req.idempotency_key}' was already used with a different payload"
                        )
                    meta = self.context_builder.inspect_payment_request_context(tenant_id, pr)
                    return pr, meta, True

            master = load_master(tenant_id, self.master_dir)
            sup = next((s for s in master.get("suppliers", []) if s.get("supplier_id") == req.supplier_id), None)
            beneficiary_ref = None
            if sup and sup.get("verified_beneficiary"):
                beneficiary_ref = f"master:{tenant_id}:{req.supplier_id}"

            history_snap = load_payment_history_snapshot(
                self.store, tenant_id, req.supplier_id, req.invoice_ref, req.currency
            )
            master_hash = compute_master_hash(master, req.supplier_id)
            policy_hash = compute_policy_hash(master)
            history_hash = compute_history_hash(history_snap)
            pr_id = f"PR-{uuid.uuid4().hex[:12].upper()}"
            dup_hash = compute_duplicate_context_hash(
                self.store, tenant_id, req.supplier_id, req.invoice_ref, exclude_pr_id=pr_id
            )

            now_dt = _utc_now()
            pr = PaymentRequest(
                id=pr_id,
                tenant_id=tenant_id,
                supplier_id=req.supplier_id,
                invoice_ref=req.invoice_ref,
                amount=req.amount,
                currency=req.currency,
                due_basis=req.due_basis,
                beneficiary_ref=beneficiary_ref,
                created_by=created_by,
                created_at=now_dt,
                updated_at=now_dt,
                transaction_id=req.transaction_id,
                idempotency_key=req.idempotency_key,
                master_hash=master_hash,
                policy_hash=policy_hash,
                history_hash=history_hash,
                duplicate_context_hash=dup_hash,
                confirmed_facts_hash=compute_confirmed_facts_hash([]),
            )
            try:
                self.store.save_payment_request(pr.model_dump(mode="json"))
            except Exception as exc:
                # Handle cross-connection / cross-process unique index race on (tenant_id, idempotency_key)
                if req.idempotency_key and _is_unique_violation(exc):
                    existing = self.store.find_payment_request_by_idempotency(tenant_id, req.idempotency_key)
                    if existing is not None:
                        pr_ex = PaymentRequest.model_validate(existing)
                        if _pr_fingerprint(pr_ex) != _request_fingerprint(req):
                            raise IdempotencyConflictError(
                                f"idempotency_key '{req.idempotency_key}' was already used with a different payload"
                            )
                        meta = self.context_builder.inspect_payment_request_context(tenant_id, pr_ex)
                        return pr_ex, meta, True
                raise
            meta = self.context_builder.inspect_payment_request_context(tenant_id, pr)
            return pr, meta, False

    def get(self, tenant_id: str, pr_id: str) -> PaymentRequest | None:
        raw = self.store.get_payment_request(tenant_id, pr_id)
        return PaymentRequest.model_validate(raw) if raw else None

    def list(self, tenant_id: str, invoice_ref: str | None = None) -> list[PaymentRequest]:
        return [
            PaymentRequest.model_validate(r)
            for r in self.store.list_payment_requests(tenant_id, invoice_ref=invoice_ref)
        ]

    def link_batch(
        self,
        tenant_id: str,
        pr_id: str,
        *,
        job_id: str,
        run_id: str | None = None,
        transaction_id: str | None = None,
        documents_hash: str | None = None,
    ) -> PaymentRequest:
        pr = self.get(tenant_id, pr_id)
        if pr is None:
            raise KeyError(f"payment request not found: {pr_id}")
        if job_id not in pr.linked_batch_ids:
            pr.linked_batch_ids.append(job_id)
        if run_id and run_id not in pr.linked_run_ids:
            pr.linked_run_ids.append(run_id)
        if transaction_id and not pr.transaction_id:
            pr.transaction_id = transaction_id
        if documents_hash and not pr.documents_hash:
            pr.documents_hash = documents_hash
        pr.updated_at = _utc_now()
        self.store.save_payment_request(pr.model_dump(mode="json"))
        return pr

    def refresh_snapshot(
        self,
        tenant_id: str,
        pr_id: str,
        *,
        run_context: dict[str, Any] | None = None,
        confirmed_facts: list[dict[str, Any]] | None = None,
    ) -> tuple[PaymentRequest, ServerContextMetadata, bool]:
        """Controlled snapshot refresh for upload / re-verification (TASK A).

        Recomputes authoritative server-side hashes (documents, master, policy,
        payment history + provenance, competing PRs, confirmed facts) and updates
        the PR baseline. NEVER validates or promotes an old verdict: returned
        ``v2_readiness_status`` is always ``NOT_ASSESSED`` until S4 Policy Gate
        re-evaluates on the new snapshot. Returns ``(updated_pr, meta, changed)``.
        """
        with self.store._lock:
            pr = self.get(tenant_id, pr_id)
            if pr is None:
                raise KeyError(f"payment request '{pr_id}' not found for tenant '{tenant_id}'")
            pre_meta = self.context_builder.inspect_payment_request_context(
                tenant_id, pr, run_context=run_context, confirmed_facts=confirmed_facts
            )
            changed = bool(pre_meta.stale) or (
                pre_meta.documents_hash is not None and pre_meta.documents_hash != pr.documents_hash
            )
            updated = pr.model_copy(
                update={
                    "documents_hash": pre_meta.documents_hash,
                    "master_hash": pre_meta.master_hash,
                    "policy_hash": pre_meta.policy_hash,
                    "history_hash": pre_meta.history_hash,
                    "duplicate_context_hash": pre_meta.duplicate_context_hash,
                    "confirmed_facts_hash": pre_meta.confirmed_facts_hash,
                    "updated_at": _utc_now(),
                }
            )
            self.store.save_payment_request(updated.model_dump(mode="json"))
            fresh_meta = self.context_builder.inspect_payment_request_context(
                tenant_id, updated, run_context=run_context, confirmed_facts=confirmed_facts
            )
            # Explicit invariant: snapshot refresh NEVER produces READY
            assert fresh_meta.v2_readiness_status == "NOT_ASSESSED"
            return updated, fresh_meta, changed

    def latest_run_context(self, tenant_id: str, pr: PaymentRequest) -> dict[str, Any] | None:
        if not pr.linked_run_ids:
            return None
        st = self.store.load(pr.linked_run_ids[-1], tenant_id)
        if not st:
            return None
        return st.get("context") or st.get("payload")

    # ---------------------------------------- Payment History (S4 OBL-AMT / RULE-036)
    def get_payment_history(
        self, tenant_id: str, supplier_id: str, invoice_ref: str, currency: str
    ) -> PaymentHistorySnapshot:
        return load_payment_history_snapshot(self.store, tenant_id, supplier_id, invoice_ref, currency)

    def confirm_no_prior_payments(
        self,
        tenant_id: str,
        supplier_id: str,
        invoice_ref: str,
        currency: str,
        *,
        confirmed_by: str,
        source: str | None = None,
        only_if_unknown: bool = False,
    ) -> PaymentHistorySnapshot:
        """Explicitly confirm no prior payment exists (CONFIRMED_NONE, distinct from UNKNOWN).

        Uses DB-atomic check-and-write under per-invoice lock so concurrent writers
        can never overwrite RECORDED or conflicting normalized payment history.
        """
        at = _utc_now().isoformat(timespec="milliseconds")
        written = self.store.confirm_payment_history_none_atomic(
            tenant_id,
            supplier_id,
            invoice_ref,
            currency,
            source=source,
            confirmed_by=confirmed_by,
            confirmed_at=at,
            only_if_unknown=only_if_unknown,
        )
        if not written:
            raise ValueError("cannot mark CONFIRMED_NONE when payment history already exists")
        return self.get_payment_history(tenant_id, supplier_id, invoice_ref, currency)

    def record_payment_history_entry(
        self, tenant_id: str, entry: PaymentHistoryEntry
    ) -> PaymentHistorySnapshot:
        """Append a server-verified payment/deposit entry for (tenant, supplier, invoice, currency)."""
        existing = self.get_payment_history(tenant_id, entry.supplier_id, entry.invoice_ref, entry.currency)
        entries = [e.model_dump(mode="json") for e in existing.entries]
        if not any(e["entry_id"] == entry.entry_id for e in entries):
            entries.append(entry.model_dump(mode="json"))
        self.store.save_payment_history(
            tenant_id,
            entry.supplier_id,
            entry.invoice_ref,
            entry.currency,
            PaymentHistoryStatus.RECORDED.value,
            entries,
            source=entry.source,
            confirmed_by=entry.confirmed_by,
            confirmed_at=entry.confirmed_at.isoformat(timespec="milliseconds"),
        )
        return self.get_payment_history(tenant_id, entry.supplier_id, entry.invoice_ref, entry.currency)
