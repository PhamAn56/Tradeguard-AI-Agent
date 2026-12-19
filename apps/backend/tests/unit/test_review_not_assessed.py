"""A NOT_ASSESSED decision (BUG-07) can never be approved through the V1 review service."""

import pytest

from app.services.review import ReviewError, approval_view, effective_decision_status, submit_review


class StubStore:
    def __init__(self, decision):
        self.state = {"run_id": "r1", "status": "awaiting_review", "context_hash": "h",
                      "decision": {"status": decision, "callback_checklist": [],
                                 "findings": [{"rule_id": "DOC-001", "outcome": "pass", "severity": "info"}]}}

    def load(self, run_id, tenant_id):
        return self.state

    def reviews(self, run_id):
        return []

    def invalidate_approval_steps(self, run_id, tenant_id, *, except_context_hash=None):
        return 0  # the S2 review flow asks the store to drop approval steps of an older snapshot


def test_cannot_approve_not_assessed():
    with pytest.raises(ReviewError) as e:
        submit_review(StubStore("not_assessed"), "r1", "t", "approve", "alice")
    assert e.value.code == "not_assessed"


@pytest.mark.parametrize("decision,expected", [("not_assessed", False), ("blocked", False),
                                               ("needs_review", True), ("ready_for_approval", True)])
def test_can_approve_view(decision, expected):
    store = StubStore(decision)
    assert approval_view(store, store.state)["can_approve"] is expected


# ---- BUG-07 through a cached V1 run -------------------------------------------------------- #
def _decision(status, findings):
    return {"status": status, "findings": findings, "counts": {}, "callback_checklist": []}


@pytest.mark.parametrize("stored", ["ready_for_approval", "needs_review"])
def test_stored_decision_without_findings_is_not_approvable(stored):
    """A run saved before the BUG-07 fix can say READY with zero findings; the review path must not trust it."""
    store = StubStore(stored)
    store.state["decision"] = _decision(stored, [])
    assert effective_decision_status(store.state) == "not_assessed"
    assert approval_view(store, store.state)["can_approve"] is False
    with pytest.raises(ReviewError) as e:
        submit_review(store, "r1", "t", "approve", "alice")
    assert e.value.code == "not_assessed"


def test_blocked_without_findings_stays_blocked():
    store = StubStore("blocked")
    store.state["decision"] = _decision("blocked", [])
    assert effective_decision_status(store.state) == "blocked"


def test_missing_decision_is_not_assessed():
    assert effective_decision_status({"decision": None}) == "not_assessed"
    assert effective_decision_status({}) == "not_assessed"


def test_decision_with_findings_keeps_its_status():
    finding = {"rule_id": "DOC-001", "outcome": "pass", "severity": "info"}
    assert effective_decision_status({"decision": _decision("ready_for_approval", [finding])}) == "ready_for_approval"


def test_reject_and_request_fix_still_work_on_not_assessed():
    """Only approval is refused; a reviewer can still reject or ask for a fix with a note."""
    class Store(StubStore):
        def add_review(self, *a, **k):
            return {"ok": True}

        def set_status(self, *a):
            pass

        def add_step(self, *a, **k):
            pass

    store = Store("not_assessed")
    assert submit_review(store, "r1", "t", "reject", "alice", note="nothing was checked") == {"ok": True}


def test_cached_stale_run_is_reused_by_v1_engine_but_cannot_be_approved(tmp_path):
    """Reproduces the cache path: Engine.run returns the stored run for identical input (graph.py is
    the V1 baseline and is not changed); the review guard is what keeps it from being approved."""
    import make_fixtures
    from app.agents.orchestrator.graph import Engine, default_registry
    from app.repositories.store import RunStore

    store = RunStore()
    engine = Engine(store=store, registry=default_registry(backoff_s=0))
    payload = make_fixtures._fix_versions(make_fixtures.clean_case())
    first = engine.run(payload)
    stale = store.load(first["run_id"], first["tenant_id"])
    stale["decision"] = _decision("ready_for_approval", [])  # how a pre-fix run looks
    store.save(stale)

    again = engine.run(payload)
    assert again.get("deduplicated") is True and again["run_id"] == first["run_id"]
    assert approval_view(store, again)["can_approve"] is False
    with pytest.raises(ReviewError) as e:
        submit_review(store, again["run_id"], again["tenant_id"], "approve", "alice")
    assert e.value.code == "not_assessed"
