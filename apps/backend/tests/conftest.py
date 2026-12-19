import copy
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(REPO / "datasets" / "synthetic"))

import make_fixtures  # noqa: E402
from app.schemas.transaction import Outcome, TransactionContext  # noqa: E402


@pytest.fixture
def raw():
    """Fresh dict of the clean demo case; mutate it, then build() it."""
    return make_fixtures._fix_versions(copy.deepcopy(make_fixtures.clean_case()))


def build(d) -> TransactionContext:
    return TransactionContext.model_validate(d)


def by_rule(findings, rule_id, subject_contains=None):
    out = [f for f in findings if f.rule_id == rule_id]
    if subject_contains is not None:
        out = [f for f in out if f.subject and subject_contains in f.subject]
    return out


def not_pass(findings):
    return [f for f in findings if f.outcome != Outcome.PASS]


def seed_pr(store, tenant_id, pr, transaction_id=None):
    """Save a Payment Request the way S1 does: as the canonical v2_contracts.PaymentRequest."""
    from datetime import datetime, timezone

    from app.schemas.v2_contracts import PaymentRequest
    data = pr.model_dump(mode="json") if hasattr(pr, "model_dump") else dict(pr)
    now = datetime.now(timezone.utc)
    canon = PaymentRequest(**{**data, "tenant_id": tenant_id, "transaction_id": transaction_id,
                              "created_at": now, "updated_at": now})
    store.save_payment_request(canon.model_dump(mode="json"))


def pr_lookup(store):
    """What PolicyGateRunner(payment_requests=...) gets: the S1 store seen through the S4 adapter."""
    from app.policies.payment_context import StorePaymentLookups
    return StorePaymentLookups(store).payment_requests
