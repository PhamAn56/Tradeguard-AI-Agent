"""Minimal repository protocols for app/domain/ (REL-03B).

Decouples domain context assembly and Payment Request lifecycle from the concrete
SQLite/PostgreSQL RunStore implementation in app/repositories/store.py.
"""

from __future__ import annotations

from typing import Any, ContextManager, Protocol


class PaymentRepositoryProtocol(Protocol):
    """Minimal persistence surface required by app/domain/ modules."""

    idempotency_index_error: str | None
    _lock: ContextManager[Any]

    def get_payment_history_record(
        self, tenant_id: str, supplier_id: str, invoice_ref: str, currency: str
    ) -> dict[str, Any] | None: ...

    def find_payment_requests(
        self, tenant_id: str, supplier_id: str, invoice_ref: str
    ) -> list[dict[str, Any]]: ...

    def find_payment_request_by_idempotency(
        self, tenant_id: str, idempotency_key: str
    ) -> dict[str, Any] | None: ...

    def save_payment_request(self, record: dict[str, Any]) -> None: ...

    def get_payment_request(self, tenant_id: str, pr_id: str) -> dict[str, Any] | None: ...

    def list_payment_requests(
        self, tenant_id: str, invoice_ref: str | None = None
    ) -> list[dict[str, Any]]: ...

    def save_payment_history(self, *args: Any, **kwargs: Any) -> Any: ...

    def confirm_payment_history_none_atomic(self, *args: Any, **kwargs: Any) -> bool: ...

    def load(self, run_id: str, tenant_id: str | None = None) -> dict[str, Any] | None: ...
