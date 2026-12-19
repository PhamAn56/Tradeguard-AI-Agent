"""S4 adapter: S1 canonical Payment Request / Payment History -> the engine views (S1/S4 handoff).

S1 owns the canonical contracts (``app.schemas.v2_contracts``) and persistence (``RunStore``). S4 owns
``PaymentRequestView`` / ``PaymentHistoryView`` (``app.schemas.transaction``), the only shapes
``amount_check`` reads. This module is the single place that converts one into the other and fills
the server-side parts of a ``TransactionContext``; nothing in it comes from a client payload.

Mapping (docs/architecture/s1-s4-contract-handoff.md):

  history status   engine view
  ---------------  ------------------------------------------------------------------------------
  UNKNOWN          ``None``              -> RULE-024/025/036 abstain, never "nothing paid"
  CONFIRMED_NONE   ``confirmed_none_paid=True``, no items
  RECORDED         ``paid_items`` from the entries (an empty list is "incomplete_history")

Provenance is carried over unchanged (``source``, ``confirmed_by``, ``confirmed_at``) and never
invented: a row without ``source`` (legacy) or an entry without source / confirmer reaches the engine
with ``source=None`` and the engine abstains. An entry kind other than deposit / payment (adjustment,
credit note, ...) is refused with ``PaymentContextError``. Currency is never converted here: the
engine compares each item with the invoice currency.

Any malformed or cross-tenant record raises ``PaymentContextError``; callers treat that as "not
assessed", never as "nothing found".
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Protocol, Union

from app.domain.context_builder import load_payment_history_snapshot
from app.schemas.transaction import PaidItem, PaidKind, TransactionContext
from app.schemas.transaction import PaymentHistory as PaymentHistoryView
from app.schemas.transaction import PaymentRequest as PaymentRequestView
from app.schemas.v2_contracts import (
    PaymentHistorySnapshot, PaymentHistoryStatus, PaymentRequest, TrustLevel,
)

_KINDS = {"deposit": PaidKind.DEPOSIT, "payment": PaidKind.PAYMENT}


class PaymentContextError(ValueError):
    """A stored or supplied Payment Request / History cannot be used as server-side evidence."""


def _kind(raw: str) -> PaidKind:
    try:
        return _KINDS[raw.strip().lower()]
    except KeyError:
        raise PaymentContextError(f"payment history entry kind {raw!r} is not supported") from None


class PaymentStore(Protocol):
    """The frozen S1 ``RunStore`` signatures S4 relies on (s1-s4-contract-handoff.md section 2)."""

    def find_payment_requests(self, tenant_id: str, supplier_id: str,
                              invoice_ref_norm: str) -> list[dict[str, Any]]: ...

    def get_payment_history_record(self, tenant_id: str, supplier_id: str, invoice_ref: str,
                                   currency: str) -> Optional[dict[str, Any]]: ...


def _canonical(pr: Union[PaymentRequest, Mapping[str, Any]]) -> PaymentRequest:
    if isinstance(pr, PaymentRequest):
        return pr
    try:
        return PaymentRequest.model_validate(dict(pr))
    except Exception as exc:  # noqa: BLE001 - pydantic ValidationError or a non-mapping
        raise PaymentContextError(f"payment request is not a valid canonical PaymentRequest ({type(exc).__name__})") from exc


def request_view(pr: Union[PaymentRequest, Mapping[str, Any]]) -> PaymentRequestView:
    """Canonical S1 Payment Request -> engine view (same values, no defaults added)."""
    c = _canonical(pr)
    return PaymentRequestView(
        id=c.id, supplier_id=c.supplier_id, invoice_ref=c.invoice_ref, amount=c.amount,
        currency=c.currency, due_basis=c.due_basis, beneficiary_ref=c.beneficiary_ref, created_by=c.created_by)


def _blank(v: Optional[str]) -> bool:
    return v is None or not str(v).strip()


def history_view(snap: Optional[PaymentHistorySnapshot]) -> Optional[PaymentHistoryView]:
    """Canonical S1 snapshot -> engine view; ``None`` when the history is unknown or not trusted."""
    if snap is None or snap.status == PaymentHistoryStatus.UNKNOWN or snap.trust_level != TrustLevel.TRUSTED:
        return None
    items = [PaidItem(kind=_kind(e.kind), amount=e.amount,
                      currency=e.currency, paid_at=e.paid_at, reference=e.entry_id) for e in snap.entries]
    source, confirmed_by = snap.source, snap.confirmed_by
    # One entry without its own provenance taints the whole record: do not let the snapshot vouch for it.
    if any(_blank(e.source) or _blank(e.confirmed_by) for e in snap.entries):
        source = None
    return PaymentHistoryView(
        invoice_ref=snap.invoice_ref, paid_items=items,
        confirmed_none_paid=snap.status == PaymentHistoryStatus.CONFIRMED_NONE,
        source=None if _blank(source) else source,
        confirmed_by=None if _blank(confirmed_by) else confirmed_by,
        confirmed_at=snap.confirmed_at)


class StorePaymentLookups:
    """Read-only server-side lookups over the S1 ``RunStore``, returning engine views."""

    def __init__(self, store: PaymentStore) -> None:
        self._store = store

    def payment_requests(self, tenant_id: str, supplier_id: str, invoice_ref_norm: str) -> list[PaymentRequestView]:
        """Earlier requests of this tenant and supplier for the invoice, across all transactions.

        Matches ``PolicyGateRunner(payment_requests=...)``. Raises on a row of another tenant or one
        that is not a valid canonical request, so the runner records "not looked up", not "none found"."""
        out: list[PaymentRequestView] = []
        for row in self._store.find_payment_requests(tenant_id, supplier_id, invoice_ref_norm):
            c = _canonical(row)
            if c.tenant_id != tenant_id:
                raise PaymentContextError("payment request lookup returned a record of another tenant")
            out.append(request_view(c))
        return out

    def payment_history(self, tenant_id: str, supplier_id: Optional[str], invoice_ref: Optional[str],
                        currency: Optional[str]) -> Optional[PaymentHistoryView]:
        """History for (tenant, supplier, invoice, currency); ``None`` when unknown. Never 0 paid."""
        # The store query is tenant-scoped; the snapshot is built for exactly this tenant.
        snap = load_payment_history_snapshot(self._store, tenant_id, supplier_id, invoice_ref, currency)  # type: ignore[arg-type]
        return history_view(snap)


def with_payment_context(ctx: TransactionContext, pr: Union[PaymentRequest, Mapping[str, Any], None],
                         lookups: StorePaymentLookups) -> TransactionContext:
    """Fill ``payment_request`` and ``payment_history`` from server-side data.

    Whatever the context already held in those fields is replaced, so a value that slipped in from
    elsewhere cannot stand in for the stored record. Without a request both stay ``None``
    (amount_check abstains). The request must belong to the context's tenant."""
    if pr is None:
        return ctx.model_copy(update={"payment_request": None, "payment_history": None})
    c = _canonical(pr)
    if c.tenant_id != ctx.tenant_id:
        raise PaymentContextError("payment request belongs to another tenant")
    history = lookups.payment_history(ctx.tenant_id, c.supplier_id, c.invoice_ref, c.currency)
    return ctx.model_copy(update={"payment_request": request_view(c), "payment_history": history})
