"""REL-H3: refusal branches of the human-control services. Every test checks the refusal code AND that nothing was written."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.agents.orchestrator.graph import Engine, default_registry
from app.core.config import load_approval_policy
from app.repositories.store import RunStore
from app.services import batch, review, s2_actions
from app.services.review import (
    ReviewError,
    ReviewForbiddenError,
    approval_view,
    compute_statuses,
    confirm_trusted_data,
    grant_waiver,
    submit_feedback,
    submit_review,
)
from tests.unit.test_review_s2 import _make_principal, _seed_run

T, RID = "t-test", "run-001"
WAIVABLE = {"rule_id": "DOC-011", "subject": "", "outcome": "fail", "severity": "major", "message": "incoterms differ"}
CTL = _make_principal(role="controller", actor_id="ctl.hoa")
FM = _make_principal()
CFO = _make_principal(role="cfo", actor_id="cfo.bob")
AGENT = _make_principal(principal_type="agent", role=None, actor_id="agent")


@pytest.fixture
def store():
    return RunStore(":memory:")


def policy_with(role="finance_manager", **changes):
    p = load_approval_policy()
    return p.model_copy(update={"roles": {**p.roles, role: p.roles[role].model_copy(update=changes)}})


def approve(store, principal=FM, *, reviewer="Alice", policy=None, note=None):
    return submit_review(store, RID, T, "approve", reviewer, note, principal=principal, policy=policy)


def nothing_approved(store):
    return store.load(RID, T)["status"] != "approved" and store.reviews(RID) == []


# ------------------------------------------------------------------ submit_review

@pytest.mark.parametrize("action,reviewer,note,code", [
    ("pay_now", "Alice", "x", "bad_action"),
    ("approve", " ", None, "missing_reviewer"),
    ("reject", "Alice", "  ", "missing_note"),
])
def test_bad_review_input_is_refused(store, action, reviewer, note, code):
    _seed_run(store)
    with pytest.raises(ReviewError) as e:
        submit_review(store, RID, T, action, reviewer, note, principal=FM)
    assert e.value.code == code and nothing_approved(store)


@pytest.mark.parametrize("action,principal,policy,code", [
    ("approve", _make_principal(role="intern"), None, "invalid_role"),
    ("approve", _make_principal(actor_id=""), None, "missing_actor_id"),
    ("request_fix", FM, policy_with(can_request_fix=False), "role_cannot_request_fix"),
    ("reject", FM, policy_with(can_reject=False), "role_cannot_reject"),
    ("approve", FM, policy_with(max_single_approval_usd=100.0, can_step1_above_limit=False), "amount_limit_exceeded"),
])
def test_review_rbac_denials_are_audited(store, action, principal, policy, code):
    _seed_run(store)
    reviewer = "" if code == "missing_actor_id" else "Alice"
    with pytest.raises(ReviewForbiddenError) as e:
        submit_review(store, RID, T, action, reviewer, "note", principal=principal, policy=policy)
    assert e.value.code == code and nothing_approved(store)
    last = store.list_harness_audit(RID, T)[-1]
    assert (last["reason_code"], bool(last["allowed"])) == (code, False)


def test_role_that_cannot_start_a_two_level_approval(store):
    _seed_run(store, amount=60000)
    policy = policy_with(can_step1_above_limit=False)
    assert approval_view(store, store.load(RID, T), FM, policy)["block_reason"] == "role_cannot_step1"
    with pytest.raises(ReviewForbiddenError) as e:
        approve(store, policy=policy)
    assert e.value.code == "role_cannot_step1" and nothing_approved(store)


def test_amount_over_personal_limit_becomes_two_level(store):
    _seed_run(store, amount=25000)
    assert approve(store, policy=policy_with(max_single_approval_usd=100.0))["approval_status"] == "pending_second_approval"


@pytest.mark.parametrize("context", [
    ["not a dict"],
    {"invoice": {"total": True, "currency": "USD"}},
    {"invoice": {"total": "12,5o0", "currency": "USD"}},
    {"invoice": {"total": -5, "currency": "USD"}},
    {"invoice": {"currency": "USD"}},
    {"po": {"total": 60000, "currency": "USD"}},
])
def test_unreadable_or_large_fallback_amount_always_needs_two_people(store, context):
    st = _seed_run(store)
    st["context"] = context
    store.save(st)
    assert approve(store)["approval_status"] == "pending_second_approval"


def test_approval_made_on_an_older_snapshot_does_not_count(store):
    st = _seed_run(store)
    legacy = _make_principal(role=None, actor_id="old", legacy_bypass=True)
    approve(store, legacy)
    store.save({**store.load(RID, T), "context_hash": "hash-v2"})
    rec = approve(store)
    assert rec["approval_status"] == "approved" and rec["context_hash"] == "hash-v2" != st["context_hash"]
    assert [e["reason_code"] for e in store.list_harness_audit(RID, T)][:1] == ["snapshot_changed"]


def test_third_approval_after_both_steps_is_refused(store):
    _seed_run(store, amount=60000)
    approve(store)
    approve(store, CFO, reviewer="Bob")
    store.set_status(RID, "pending_second_approval")  # status and steps out of sync
    with pytest.raises(ReviewError) as e:
        approve(store, _make_principal(role="cfo", actor_id="cfo.eve"), reviewer="Eve")
    assert e.value.code == "not_reviewable"


def test_unexpected_database_error_is_not_reported_as_a_concurrent_approval(store, monkeypatch):
    _seed_run(store)
    monkeypatch.setattr(store, "add_approval_step", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        approve(store)
    assert nothing_approved(store)


def test_approval_view_explains_who_must_act_next(store):
    _seed_run(store, amount=60000)
    view = lambda p, policy=None: approval_view(store, store.load(RID, T), p, policy)["block_reason"]  # noqa: E731
    assert view(AGENT) == "agent_forbidden"
    approve(store)
    assert view(FM) == "step2_role_required"
    assert view(_make_principal(role="cfo", actor_id="fm.alice")) == "maker_checker_same_actor"
    assert view(CFO) is None
    _seed_run(store, run_id=RID, context_hash="hash-v2", amount=25000)
    assert view(FM, policy_with(max_single_approval_usd=100.0, can_step1_above_limit=False)) == "amount_limit_exceeded"


def test_statuses_of_a_run_rejected_before_or_after_verification():
    assert compute_statuses({"status": "rejected"})["execution_status"] == "rejected"
    assert compute_statuses({"status": "fix_requested", "decision": {}})["approval_status"] == "fix_requested"


# ------------------------------------------------------------------ waiver

def waive(store, principal=CTL, key="DOC-011|", ref="email:77", **kw):
    return grant_waiver(store, RID, T, principal, key, "buyer confirmed", ref, **kw)


@pytest.mark.parametrize("setup,kwargs,code", [
    ({"run_id": "other"}, {}, "not_found"),
    ({"status": "approved"}, {}, "not_reviewable"),
    ({}, {"ref": " "}, "missing_evidence"),
    ({}, {"key": "DOC-999|"}, "unknown_finding"),
    ({}, {"expires_at": "next week"}, "bad_expiry"),
    ({}, {"expires_at": "2020-01-01T00:00:00"}, "bad_expiry"),
    ({}, {"expires_at": (datetime.now(UTC) + timedelta(days=400)).isoformat()}, "bad_expiry"),
    ({"context_hash": ""}, {}, "not_assessed"),
])
def test_waiver_refusals_write_nothing(store, setup, kwargs, code):
    _seed_run(store, decision_status="needs_review", findings=[WAIVABLE], **setup)
    with pytest.raises(ReviewError) as e:
        waive(store, **kwargs)
    assert e.value.code == code
    if "run_id" not in setup:
        assert store.list_waivers(RID, T) == []


def test_waiver_needs_an_identified_controller(store):
    _seed_run(store, decision_status="needs_review", findings=[WAIVABLE])
    with pytest.raises(ReviewForbiddenError) as e:
        waive(store, _make_principal(role="controller", actor_id=""))
    assert e.value.code == "missing_actor_id" and store.list_waivers(RID, T) == []


def test_waiver_fails_closed_when_the_gate_crashes(store, monkeypatch):
    st = _seed_run(store, decision_status="needs_review", findings=[WAIVABLE])
    monkeypatch.setattr(review, "is_v2_run", lambda _s: True)
    monkeypatch.setattr("app.policies.evaluate.evaluate_run", lambda *a, **k: 1 / 0)
    with pytest.raises(ReviewError) as e:
        review.reverify(store, st, load_approval_policy(), persist=False)
    assert e.value.code == "reverify_failed" and "ZeroDivisionError" in str(e.value)


def test_revoke_waiver_refuses_closed_runs_and_unknown_waivers(store):
    policy = load_approval_policy()
    with pytest.raises(ReviewError, match="Run closed"):
        s2_actions.revoke(store, _seed_run(store, status="approved"), 1, "ctl", "r", policy)
    with pytest.raises(ReviewError, match="Unknown or revoked"):
        s2_actions.revoke(store, _seed_run(store), 1, "ctl", "r", policy)


def test_revoking_a_waiver_voids_the_first_approval(store):
    _seed_run(store, decision_status="needs_review", findings=[WAIVABLE], amount=60000)
    seq = waive(store)["seq"]
    submit_review(store, RID, T, "approve", "Alice", "waived", ["DOC-011|"], principal=FM)
    assert store.load(RID, T)["status"] == "pending_second_approval"
    s2_actions.revoke(store, store.load(RID, T), seq, "ctl", "wrong evidence", load_approval_policy())
    assert store.load(RID, T)["status"] == "awaiting_review"
    assert store.list_approval_steps(RID, T, active_only=True) == []


# ------------------------------------------------------------------ trusted data, feedback

@pytest.mark.parametrize("run_id,field,principal,exc,code", [
    ("missing", "swift", CTL, ReviewError, "not_found"),
    (RID, " ", CTL, ReviewError, "missing_field_name"),
    (RID, "swift", _make_principal(role="controller", actor_id=""), ReviewForbiddenError, "missing_actor_id"),
])
def test_trusted_data_refusals(store, run_id, field, principal, exc, code):
    _seed_run(store)
    with pytest.raises(exc) as e:
        confirm_trusted_data(store, run_id, T, principal, field, "called back", "call:1")
    assert e.value.code == code and store.list_trusted_confirmations(RID, T) == []


@pytest.mark.parametrize("run_id,finding,verdict,code", [
    ("missing", "DOC-001", "true_positive", "not_found"),
    (RID, "  ", "true_positive", "missing_finding_id"),
    (RID, "DOC-001", "maybe", "invalid_verdict"),
])
def test_feedback_refusals(store, run_id, finding, verdict, code):
    _seed_run(store)
    with pytest.raises(ReviewError) as e:
        submit_feedback(store, run_id, T, FM, finding, verdict, "note")
    assert e.value.code == code and store.list_review_feedback(RID, T) == []


# ------------------------------------------------------------------ batch upload

def run_batch(files):
    store = RunStore(":memory:")
    return batch.process_batch(store, Engine(store=store, registry=default_registry(0)), "t-harbourline", files)


@pytest.mark.parametrize("files,msg", [([], "no files"), ([("a.pdf", b"x")] * 13, "at most 12")])
def test_batch_size_limits(files, msg):
    with pytest.raises(ValueError, match=msg):
        run_batch(files)


def test_oversized_and_corrupt_files_are_reported_not_raised(monkeypatch):
    monkeypatch.setattr(batch, "MAX_BYTES", 20)
    job = run_batch([("big.pdf", b"%PDF-" + b"0" * 50), ("broken.pdf", b"%PDF-1.4 nope")])
    assert job["status"] == "failed" and job["run_id"] is None
    assert [f["status"] for f in job["files"]][0] == "rejected" and len(job["files"]) == 2


def test_documents_that_cannot_be_assembled_fail_the_job(monkeypatch):
    def refuse(*_a, **_k):
        raise batch.AssemblyError("two different invoices")
    monkeypatch.setattr(batch, "extract", lambda _d, name: {"sha256": "s" * 64, "doc_type": "INVOICE", "name": name})
    monkeypatch.setattr(batch, "assemble", refuse)
    job = run_batch([("a.pdf", b"%PDF-1.4")])
    assert (job["status"], job["error"], job["run_id"]) == ("failed", "two different invoices", None)
