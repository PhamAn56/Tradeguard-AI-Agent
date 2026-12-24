"""The three demo cases as full V2 Payment Request runs, for S4 samples and controls (synthetic data only).

``datasets/synthetic`` holds V1-style context files. A V2 run also needs a Payment Request, a confirmed Payment
History and a server context; ``v2_run`` builds them the way S1 does (``PaymentRequestService``), runs the V1
checks (``Engine``) and then the S4 Policy Gate (``evaluate_run``). Nothing is invented: the request amount is
the amount due the engine computes from the invoice, and the history is confirmed "none paid" with a source.

    case2   price above the PO on one line (email revision exists, not confirmed)      -> mismatch
    case3   account / bank / sender domain changed without verification                -> beneficiary change
    case4   the clean case without its bill of lading                                  -> missing document
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from app.agents.orchestrator.graph import Engine
from app.core.paths import SYNTHETIC_DIR
from app.domain.payment_request import PaymentRequestService
from app.engines.normalize import money
from app.policies.evaluate import evaluate_run
from app.repositories.store import RunStore
from app.schemas.transaction import TransactionContext
from app.schemas.v2_contracts import PaymentRequestCreate

CASES: dict[str, tuple[str, Callable[[dict], None] | None]] = {
    "case1": ("case1_clean", None),
    "case2": ("case2_mismatch", None),
    "case3": ("case3_beneficiary_change", None),
    "case4": ("case1_clean", lambda p: p.pop("bill_of_lading")),
}


def load_case(name: str) -> dict[str, Any]:
    fixture, mutate = CASES[name]
    payload = json.loads((SYNTHETIC_DIR / f"{fixture}.json").read_text(encoding="utf-8"))
    if mutate:
        mutate(payload)
    return payload


def v2_run(payload: dict[str, Any], store: RunStore | None = None, *, transaction_id: str | None = None
           ) -> tuple[dict[str, Any], RunStore]:
    """Run ``payload`` as a V2 Payment Request: V1 checks, then the S4 Policy Gate. Returns (state, store)."""
    store = store or RunStore()
    payload = copy.deepcopy(payload)
    ctx = TransactionContext.model_validate(payload)
    tenant, supplier = ctx.tenant_id, ctx.supplier_id or payload.get("supplier_id")
    inv = ctx.invoice
    invoice_ref, currency = inv.invoice_number.value, inv.currency.value
    amount = money(inv.total.value - money(inv.total.value * ctx.payment_terms.deposit_pct / Decimal(100)))
    tx = transaction_id or payload.get("transaction_id") or "TX-SAMPLE"
    svc = PaymentRequestService(store)
    svc.confirm_no_prior_payments(tenant, supplier, invoice_ref, currency,
                                  confirmed_by="ap.lead@sample", source="sample: AP ledger export")
    pr, meta, _ = svc.create(
        tenant, PaymentRequestCreate(supplier_id=supplier, invoice_ref=invoice_ref, amount=amount, currency=currency,
                                     due_basis="against_copy_bl", transaction_id=tx),
        created_by="ap.user")
    payload["transaction_id"] = tx
    payload["_payment_request"] = pr.model_dump(mode="json")
    payload["_server_context"] = meta.model_dump(mode="json")
    state = Engine(store).run(payload)
    return evaluate_run(store, state["run_id"], tenant), store
