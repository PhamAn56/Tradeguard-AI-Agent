"""A NOT_ASSESSED decision (BUG-07) can never be approved through the V1 review service."""

import pytest

from app.services.review import ReviewError, approval_view, submit_review


class StubStore:
    def __init__(self, decision):
        self.state = {"run_id": "r1", "status": "awaiting_review", "context_hash": "h",
                      "decision": {"status": decision, "findings": [], "callback_checklist": []}}

    def load(self, run_id, tenant_id):
        return self.state

    def reviews(self, run_id):
        return []


def test_cannot_approve_not_assessed():
    with pytest.raises(ReviewError) as e:
        submit_review(StubStore("not_assessed"), "r1", "t", "approve", "alice")
    assert e.value.code == "not_assessed"


@pytest.mark.parametrize("decision,expected", [("not_assessed", False), ("blocked", False),
                                               ("needs_review", True), ("ready_for_approval", True)])
def test_can_approve_view(decision, expected):
    store = StubStore(decision)
    assert approval_view(store, store.state)["can_approve"] is expected
