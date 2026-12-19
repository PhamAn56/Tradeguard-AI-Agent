"""Unit tests for Task T5: Human Control Service (review.py).

Covers AC-05, AC-06, AC-07, AC-09, AC-11, AC-12.
"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from app.core.auth import Principal
from app.core.config import load_approval_policy
from app.repositories.store import RunStore, now
from app.services.review import (
    grant_waiver,
    ReviewError,
    ReviewForbiddenError,
    approval_view,
    compute_statuses,
    confirm_trusted_data,
    finding_key,
    submit_feedback,
    submit_review,
)


def _make_principal(
    *,
    principal_type: str = "human",
    role: Optional[str] = "finance_manager",
    actor_id: str = "fm.alice",
    tenant_id: str = "t-test",
    auth_mode: str = "demo",
    legacy_bypass: bool = False,
) -> Principal:
    return Principal(
        principal_type=principal_type,
        role=role,
        actor_id=actor_id,
        tenant_id=tenant_id,
        auth_mode=auth_mode,
        legacy_bypass=legacy_bypass,
    )


# A READY decision needs at least one verified finding: "ready_for_approval" with no findings means nothing
# was checked (BUG-07, S4 effective_decision_status), so fixtures that expect READY carry one passing check.
VERIFIED_PASS = {"rule_id": "DOC-001", "subject": "invoice", "outcome": "pass", "severity": "info", "message": "ok"}


def _seed_run(
    store: RunStore,
    *,
    run_id: str = "run-001",
    tenant_id: str = "t-test",
    transaction_id: str = "tx-001",
    context_hash: str = "hash-v1",
    status: str = "awaiting_review",
    decision_status: Optional[str] = "ready_for_approval",
    findings: Optional[list[dict[str, Any]]] = None,
    callback_checklist: Optional[list[dict[str, Any]]] = None,
    amount: float = 25000.0,
    currency: str = "USD",
    supplier_id: str = "sup-vn-01",
) -> dict[str, Any]:
    decision: Optional[dict[str, Any]]
    if decision_status is None:
        decision = None
    else:
        decision = {
            "status": decision_status,
            "findings": findings if findings is not None else [dict(VERIFIED_PASS)],
            "callback_checklist": callback_checklist or [],
            "counts": {},
        }
    state: dict[str, Any] = {
        "run_id": run_id,
        "run_key": f"key-{run_id}",
        "tenant_id": tenant_id,
        "transaction_id": transaction_id,
        "context_hash": context_hash,
        "status": status,
        "decision": decision,
        "context": {
            "supplier_id": supplier_id,
            "invoice": {
                "total": {"value": amount},
                "currency": {"value": currency},
            },
        },
        "created_at": now(),
    }
    store.save(state)
    return state


# ---------------------------------------------------------------------------
# AC-05: Readiness, Superseded, NEEDS_REVIEW, Critical Waive, Checklist, Note
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-05"])
def test_ac05_blocks_blocked_not_assessed_and_superseded(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    cfo = _make_principal(role="cfo", actor_id="cfo.bob")

    # BLOCKED
    _seed_run(store, run_id="run-blk", decision_status="blocked")
    with pytest.raises(ReviewError) as exc_blk:
        submit_review(store, "run-blk", "t-test", "approve", "Bob", "override", principal=cfo, policy=policy)
    assert exc_blk.value.code == "blocked"

    # NOT_ASSESSED (decision is None or status='not_assessed')
    _seed_run(store, run_id="run-na-1", decision_status=None)
    with pytest.raises(ReviewError) as exc_na1:
        submit_review(store, "run-na-1", "t-test", "approve", "Bob", "ok", principal=cfo, policy=policy)
    assert exc_na1.value.code == "not_assessed"

    _seed_run(store, run_id="run-na-2", decision_status="not_assessed")
    with pytest.raises(ReviewError) as exc_na2:
        submit_review(store, "run-na-2", "t-test", "approve", "Bob", "ok", principal=cfo, policy=policy)
    assert exc_na2.value.code == "not_assessed"

    # SUPERSEDED
    _seed_run(store, run_id="run-sup", status="superseded", decision_status="ready_for_approval")
    with pytest.raises(ReviewError) as exc_sup:
        submit_review(store, "run-sup", "t-test", "approve", "Bob", "ok", principal=cfo, policy=policy)
    assert exc_sup.value.code == "superseded"


@pytest.mark.parametrize("_ac", ["AC-05"])
def test_ac05_needs_review_ack_critical_checklist_and_note(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    fm = _make_principal(role="finance_manager", actor_id="fm.alice")

    # Open critical finding even if decision_status says needs_review -> must refuse
    crit_finding = {"rule_id": "E03-01", "subject": "bank", "outcome": "fail", "severity": "critical"}
    _seed_run(
        store,
        run_id="run-crit",
        decision_status="needs_review",
        findings=[crit_finding],
    )
    with pytest.raises(ReviewError) as exc_crit:
        submit_review(
            store,
            "run-crit",
            "t-test",
            "approve",
            "Alice",
            "trying to waive critical",
            [finding_key(crit_finding)],
            principal=fm,
            policy=policy,
        )
    assert exc_crit.value.code == "critical_finding_open"

    # NEEDS_REVIEW with warning finding + callback checklist
    warn_finding = {"rule_id": "SHP-002", "subject": "gross", "outcome": "warn", "severity": "warning"}
    _seed_run(
        store,
        run_id="run-nr",
        decision_status="needs_review",
        findings=[warn_finding],
        callback_checklist=[{"step": "Call verified phone"}, {"step": "Confirm bank suffix"}],
    )

    # P0-A: no waiver -> refused even with ack + note (a note is not a waiver)
    with pytest.raises(ReviewError) as exc_w:
        submit_review(store, "run-nr", "t-test", "approve", "Alice", "fine", [finding_key(warn_finding)],
                      principal=fm, policy=policy)
    assert exc_w.value.code == "needs_waiver"
    ctrl = _make_principal(role="controller", actor_id="ctrl.hoa")
    grant_waiver(store, "run-nr", "t-test", ctrl, finding_key(warn_finding), "within tolerance", "doc-7",
                 policy=policy)

    # Missing ack
    with pytest.raises(ReviewError) as exc_ack:
        submit_review(store, "run-nr", "t-test", "approve", "Alice", "looks fine", [], principal=fm, policy=policy)
    assert exc_ack.value.code == "unacknowledged"

    # Missing note
    with pytest.raises(ReviewError) as exc_note:
        submit_review(
            store, "run-nr", "t-test", "approve", "Alice", None, [finding_key(warn_finding)], principal=fm, policy=policy
        )
    assert exc_note.value.code == "missing_note"

    # Incomplete checklist
    store.set_check("run-nr", 0, True, "AP Lan")
    with pytest.raises(ReviewError) as exc_chk:
        submit_review(
            store,
            "run-nr",
            "t-test",
            "approve",
            "Alice",
            "verified qty",
            [finding_key(warn_finding)],
            principal=fm,
            policy=policy,
        )
    assert exc_chk.value.code == "checklist_open"

    # Complete checklist -> succeeds
    store.set_check("run-nr", 1, True, "AP Lan")
    rec = submit_review(
        store,
        "run-nr",
        "t-test",
        "approve",
        "Alice",
        "verified qty and callback",
        [finding_key(warn_finding)],
        principal=fm,
        policy=policy,
    )
    assert rec["action"] == "approve"
    assert store.load("run-nr", "t-test")["status"] == "approved"


# ---------------------------------------------------------------------------
# AC-06: Agent Forbidden, RBAC, Maker-Checker Same Actor, Audit + V1 Compat
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_ac06_blocks_agent_and_unauthorized_roles_with_audit(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    _seed_run(store, run_id="run-rbac", amount=10000.0, currency="USD")

    agent = _make_principal(principal_type="agent", role=None, actor_id="agent")
    with pytest.raises(ReviewForbiddenError) as exc_agent:
        submit_review(store, "run-rbac", "t-test", "approve", "Agent", "auto", principal=agent, policy=policy)
    assert exc_agent.value.code == "agent_forbidden"

    ap = _make_principal(role="ap", actor_id="ap.lan")
    with pytest.raises(ReviewForbiddenError) as exc_ap:
        submit_review(store, "run-rbac", "t-test", "approve", "Lan", "approve", principal=ap, policy=policy)
    assert exc_ap.value.code == "role_cannot_approve"

    controller = _make_principal(role="controller", actor_id="ctrl.minh")
    with pytest.raises(ReviewForbiddenError) as exc_ctrl:
        submit_review(store, "run-rbac", "t-test", "approve", "Minh", "approve", principal=controller, policy=policy)
    assert exc_ctrl.value.code == "role_cannot_approve"

    # Audit log must record all 3 forbidden attempts
    audits = store.list_harness_audit("run-rbac", "t-test")
    denied = [a for a in audits if a["allowed"] is False]
    assert len(denied) == 3
    assert [a["reason_code"] for a in denied] == [
        "agent_forbidden",
        "role_cannot_approve",
        "role_cannot_approve",
    ]

    # AP can still request_fix / reject with a note
    rec = submit_review(store, "run-rbac", "t-test", "request_fix", "Lan", "need revised invoice", principal=ap, policy=policy)
    assert rec["action"] == "request_fix"
    assert store.load("run-rbac", "t-test")["status"] == "fix_requested"


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_ac06_blocks_same_actor_maker_checker_and_non_cfo_step2(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    _seed_run(store, run_id="run-mc", amount=75000.0, currency="USD")

    cfo1 = _make_principal(role="cfo", actor_id="CFO.Alice")
    res1 = submit_review(store, "run-mc", "t-test", "approve", "CFO.Alice", "step 1", principal=cfo1, policy=policy)
    assert res1["approval_status"] == "pending_second_approval"
    assert store.load("run-mc", "t-test")["status"] == "pending_second_approval"

    # Same actor with different case/whitespace must be blocked (403) + audited
    cfo1_variant = _make_principal(role="cfo", actor_id="  cfo.alice  ")
    with pytest.raises(ReviewForbiddenError) as exc_same:
        submit_review(store, "run-mc", "t-test", "approve", "  cfo.alice  ", "step 2", principal=cfo1_variant, policy=policy)
    assert exc_same.value.code == "maker_checker_same_actor"

    # Finance Manager cannot perform step 2 even if distinct actor
    fm2 = _make_principal(role="finance_manager", actor_id="fm.charlie")
    with pytest.raises(ReviewForbiddenError) as exc_fm:
        submit_review(store, "run-mc", "t-test", "approve", "Charlie", "step 2", principal=fm2, policy=policy)
    assert exc_fm.value.code == "step2_role_required"

    audits = store.list_harness_audit("run-mc", "t-test")
    denied_codes = [a["reason_code"] for a in audits if a["allowed"] is False]
    assert "maker_checker_same_actor" in denied_codes
    assert "step2_role_required" in denied_codes


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_ac06_v1_legacy_call_signature_remains_compatible(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-big", amount=120000.0, currency="USD")
    # legacy caller can no longer skip two-level approval on a large amount (ATTENTION.md bypass)
    with pytest.raises(ReviewForbiddenError) as e:
        submit_review(store, "run-big", "t-test", "approve", "Legacy Reviewer", "ok", [])
    assert e.value.code == "role_required"

    _seed_run(store, run_id="run-v1", amount=12000.0, currency="USD")
    # V1 caller passes no principal and no policy -> single approval below the threshold
    rec = submit_review(store, "run-v1", "t-test", "approve", "Legacy Reviewer", "ok", [])
    assert rec["action"] == "approve"
    state = store.load("run-v1", "t-test")
    assert state["status"] == "approved"

    view = approval_view(store, state)
    assert view["approval_valid"] is True
    assert view["last"]["reviewer"] == "Legacy Reviewer"


# ---------------------------------------------------------------------------
# AC-11: Currency Conversion, Unknown Currency Fail-Closed, Two-Level Approval
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-11"])
def test_ac11_single_level_within_limit_and_two_level_above_limit(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    fm = _make_principal(role="finance_manager", actor_id="fm.alice")
    cfo = _make_principal(role="cfo", actor_id="cfo.bob")

    # 300,000 HKD * 0.128 = 38,400 USD <= 50,000 USD -> single level by FM
    _seed_run(store, run_id="run-hkd-ok", amount=300000.0, currency="HKD")
    res_ok = submit_review(store, "run-hkd-ok", "t-test", "approve", "Alice", "within limit", principal=fm, policy=policy)
    assert res_ok["approval_status"] == "approved"
    assert res_ok["requires_two_level"] is False
    assert store.load("run-hkd-ok", "t-test")["status"] == "approved"

    # 50,000 EUR * 1.08 = 54,000 USD > 50,000 USD -> two-level required
    _seed_run(store, run_id="run-eur-2l", amount=50000.0, currency="EUR")
    res_s1 = submit_review(store, "run-eur-2l", "t-test", "approve", "Alice", "step 1 ok", principal=fm, policy=policy)
    assert res_s1["approval_status"] == "pending_second_approval"
    assert res_s1["step_no"] == 1
    assert res_s1["requires_two_level"] is True

    state_mid = store.load("run-eur-2l", "t-test")
    view_mid = approval_view(store, state_mid, principal=cfo, policy=policy)
    assert view_mid["readiness_status"] == "READY"
    assert view_mid["execution_status"] == "completed"
    assert view_mid["approval_status"] == "pending_second_approval"
    assert view_mid["can_approve"] is True
    assert len(view_mid["active_approval_steps"]) == 1

    # Distinct CFO completes step 2
    res_s2 = submit_review(store, "run-eur-2l", "t-test", "approve", "Bob", "step 2 ok", principal=cfo, policy=policy)
    assert res_s2["approval_status"] == "approved"
    assert res_s2["step_no"] == 2
    state_end = store.load("run-eur-2l", "t-test")
    assert state_end["status"] == "approved"
    view_end = approval_view(store, state_end, principal=cfo, policy=policy)
    assert view_end["approval_status"] == "approved"
    assert view_end["approval_valid"] is True


@pytest.mark.parametrize("_ac", ["AC-11"])
def test_ac11_unknown_currency_fail_closed_requires_two_level(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    fm = _make_principal(role="finance_manager", actor_id="fm.alice")
    cfo = _make_principal(role="cfo", actor_id="cfo.bob")

    # Small amount in unknown currency THB -> fail-closed requires 2-level
    _seed_run(store, run_id="run-thb", amount=100.0, currency="THB")
    res1 = submit_review(store, "run-thb", "t-test", "approve", "Alice", "step 1", principal=fm, policy=policy)
    assert res1["approval_status"] == "pending_second_approval"
    assert res1["requires_two_level"] is True

    res2 = submit_review(store, "run-thb", "t-test", "approve", "Bob", "step 2", principal=cfo, policy=policy)
    assert res2["approval_status"] == "approved"
    assert store.load("run-thb", "t-test")["status"] == "approved"


# ---------------------------------------------------------------------------
# AC-07: Snapshot (context_hash) Change Invalidates Prior Approval
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-07"])
def test_ac07_context_hash_change_invalidates_step1_and_final_approval(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    fm = _make_principal(role="finance_manager", actor_id="fm.alice")
    cfo = _make_principal(role="cfo", actor_id="cfo.bob")

    # Step 1 on hash-v1 for 80,000 USD
    state = _seed_run(store, run_id="run-snap", context_hash="hash-v1", amount=80000.0, currency="USD")
    submit_review(store, "run-snap", "t-test", "approve", "Alice", "step 1", principal=fm, policy=policy)
    assert store.load("run-snap", "t-test")["status"] == "pending_second_approval"

    # Simulate transaction data mutation changing context_hash to hash-v2
    mutated = store.load("run-snap", "t-test")
    mutated["context_hash"] = "hash-v2"
    store.save(mutated)

    view = approval_view(store, mutated, principal=cfo, policy=policy)
    assert view["snapshot_changed"] is True
    assert view["approval_status"] == "invalidated_snapshot_changed"
    assert view["approval_valid"] is False
    assert view["active_approval_steps"] == []

    # approval_view is read-only: old step is invalidated when submit_review runs on hash-v2
    res_new_s1 = submit_review(store, "run-snap", "t-test", "approve", "Bob", "re-approve s1", principal=cfo, policy=policy)
    assert res_new_s1["step_no"] == 1
    assert res_new_s1["approval_status"] == "pending_second_approval"

    all_steps = store.list_approval_steps("run-snap", "t-test")
    assert len(all_steps) == 2
    old_steps = [s for s in all_steps if s["context_hash"] == "hash-v1"]
    new_steps = [s for s in all_steps if s["context_hash"] == "hash-v2"]
    assert old_steps[0]["status"] == "invalidated"
    assert new_steps[0]["status"] == "active"

    # Also verify final approval invalidation + re-approval + audit when context_hash changes
    _seed_run(store, run_id="run-snap-final", context_hash="hash-a", amount=10000.0, currency="USD")
    submit_review(store, "run-snap-final", "t-test", "approve", "Alice", "ok", principal=fm, policy=policy)
    final_st = store.load("run-snap-final", "t-test")
    final_st["context_hash"] = "hash-b"
    store.save(final_st)

    view_final = approval_view(store, final_st, principal=fm, policy=policy)
    assert view_final["snapshot_changed"] is True
    assert view_final["approval_valid"] is False
    assert view_final["approval_status"] == "invalidated_snapshot_changed"
    assert view_final["can_review"] is True
    assert view_final["can_approve"] is True

    reapproved = submit_review(store, "run-snap-final", "t-test", "approve", "Alice", "re-approved on hash-b", principal=fm, policy=policy)
    assert reapproved["approval_status"] == "approved"
    assert store.load("run-snap-final", "t-test")["status"] == "approved"
    audits = store.list_harness_audit("run-snap-final", "t-test")
    assert any(a["event_type"] == "approval_invalidated" and a["reason_code"] == "snapshot_changed" for a in audits)


# ---------------------------------------------------------------------------
# AC-09: Trusted Data Confirmation (Controller Only)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-09"])
def test_ac09_confirm_trusted_data_controller_only(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    _seed_run(store, run_id="run-td", context_hash="hash-td-1")

    for bad_principal in (
        _make_principal(principal_type="agent", role=None, actor_id="agent"),
        _make_principal(role="ap", actor_id="ap.lan"),
        _make_principal(role="finance_manager", actor_id="fm.alice"),
        _make_principal(role="cfo", actor_id="cfo.bob"),
    ):
        with pytest.raises(ReviewForbiddenError):
            confirm_trusted_data(
                store,
                "run-td",
                "t-test",
                bad_principal,
                "beneficiary_account",
                "verified via bank letter",
                "doc-bank-letter-01",
                policy,
            )

    audits = store.list_harness_audit("run-td", "t-test")
    assert len([a for a in audits if a["allowed"] is False]) == 4

    # Controller with empty reason -> ReviewError
    ctrl = _make_principal(role="controller", actor_id="ctrl.minh")
    with pytest.raises(ReviewError) as exc_reason:
        confirm_trusted_data(store, "run-td", "t-test", ctrl, "beneficiary_account", "   ", "ref-1", policy)
    assert exc_reason.value.code == "missing_reason"

    # Controller missing both evidence_ref and evidence -> ReviewError
    with pytest.raises(ReviewError) as exc_ev:
        confirm_trusted_data(store, "run-td", "t-test", ctrl, "beneficiary_account", "verified", None, policy)
    assert exc_ev.value.code == "missing_evidence"

    # Controller with valid reason + evidence_ref -> succeeds
    rec = confirm_trusted_data(
        store,
        "run-td",
        "t-test",
        ctrl,
        "beneficiary_account",
        "Verified via signed bank confirmation letter",
        "doc-bank-letter-01",
        policy,
    )
    assert rec["role"] == "controller"
    assert rec["field_name"] == "beneficiary_account"
    assert rec["context_hash"] == "hash-td-1"
    rows = store.list_trusted_confirmations("run-td", "t-test")
    assert len(rows) == 1
    assert rows[0]["actor_id"] == "ctrl.minh"


# ---------------------------------------------------------------------------
# AC-12: Human Feedback Recording & Agent Blocking
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-12"])
def test_ac12_submit_feedback_human_allowed_agent_blocked(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-fb", context_hash="hash-fb-1")

    agent = _make_principal(principal_type="agent", role=None, actor_id="agent")
    with pytest.raises(ReviewForbiddenError) as exc_ag:
        submit_feedback(store, "run-fb", "t-test", agent, "E01-01", "false_positive", "agent guess")
    assert exc_ag.value.code == "agent_forbidden"
    audits = store.list_harness_audit("run-fb", "t-test")
    assert len(audits) == 1 and audits[0]["allowed"] is False

    # Invalid verdict
    ap = _make_principal(role="ap", actor_id="ap.lan")
    with pytest.raises(ReviewError) as exc_v:
        submit_feedback(store, "run-fb", "t-test", ap, "E01-01", "maybe_ok", "not valid")
    assert exc_v.value.code == "invalid_verdict"

    # All 4 human roles with valid verdicts
    for role, actor, verdict in (
        ("ap", "ap.lan", "true_positive"),
        ("finance_manager", "fm.alice", "false_positive"),
        ("cfo", "cfo.bob", "layout_correction"),
        ("controller", "ctrl.minh", "true_positive"),
    ):
        p = _make_principal(role=role, actor_id=actor)
        rec = submit_feedback(store, "run-fb", "t-test", p, "E01-01", verdict, f"note by {role}")
        assert rec["verdict"] == verdict
        assert rec["context_hash"] == "hash-fb-1"

    rows = store.list_review_feedback("run-fb", "t-test")
    assert len(rows) == 4
    assert [r["role"] for r in rows] == ["ap", "finance_manager", "cfo", "controller"]


@pytest.mark.parametrize("_ac", ["AC-11"])
def test_ac11_compute_statuses_separation(_ac):
    s1 = compute_statuses({"status": "awaiting_review", "decision": {"status": "ready_for_approval", "findings": [dict(VERIFIED_PASS)]}})
    assert s1 == {"readiness_status": "READY", "execution_status": "completed", "approval_status": "pending"}

    s2 = compute_statuses({"status": "awaiting_review", "decision": None})
    assert s2 == {"readiness_status": "NOT_ASSESSED", "execution_status": "completed", "approval_status": "not_required"}

    s3 = compute_statuses({"status": "approved", "decision": {"status": "ready_for_approval", "findings": [dict(VERIFIED_PASS)]}}, snapshot_changed=True)
    assert s3 == {
        "readiness_status": "READY",
        "execution_status": "completed",
        "approval_status": "invalidated_snapshot_changed",
    }


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_ac06_strict_mode_maker_checker_uses_token_actor_id_and_rbac_before_reviewer(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    _seed_run(store, run_id="run-strict", amount=80000.0, currency="USD")

    # RBAC check happens before empty reviewer check
    ap_strict = _make_principal(role="ap", actor_id="tok-ap-1", auth_mode="strict")
    with pytest.raises(ReviewForbiddenError) as exc_ap:
        submit_review(store, "run-strict", "t-test", "approve", "", "note", principal=ap_strict, policy=policy)
    assert exc_ap.value.code == "role_cannot_approve"

    # Strict mode allows empty reviewer (falls back to token actor_id)
    cfo_tok = _make_principal(role="cfo", actor_id="tok-cfo-1", auth_mode="strict")
    res1 = submit_review(store, "run-strict", "t-test", "approve", "", "step 1", principal=cfo_tok, policy=policy)
    assert res1["approval_status"] == "pending_second_approval"
    assert res1["reviewer"] == "tok-cfo-1"

    # Same token actor_id with a different reviewer display name is STILL blocked (403)
    with pytest.raises(ReviewForbiddenError) as exc_same:
        submit_review(
            store, "run-strict", "t-test", "approve", "Different Display Name", "step 2", principal=cfo_tok, policy=policy
        )
    assert exc_same.value.code == "maker_checker_same_actor"
    audits = store.list_harness_audit("run-strict", "t-test")
    assert any(a["allowed"] is False and a["reason_code"] == "maker_checker_same_actor" for a in audits)


@pytest.mark.parametrize("_ac", ["AC-11"])
def test_ac11_exact_threshold_boundary_50000_vs_50000_01_and_no_cross_doc_currency(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    fm = _make_principal(role="finance_manager", actor_id="fm.alice")

    # Exact 50,000.0 USD -> single-level approval succeeds
    _seed_run(store, run_id="run-50k", amount=50000.0, currency="USD")
    r1 = submit_review(store, "run-50k", "t-test", "approve", "Alice", "exact limit", principal=fm, policy=policy)
    assert r1["approval_status"] == "approved"
    assert r1["requires_two_level"] is False

    # 50,000.01 USD -> requires two-level approval
    _seed_run(store, run_id="run-50k-01", amount=50000.01, currency="USD")
    r2 = submit_review(store, "run-50k-01", "t-test", "approve", "Alice", "over limit", principal=fm, policy=policy)
    assert r2["approval_status"] == "pending_second_approval"
    assert r2["requires_two_level"] is True

    # Invoice has total without currency, PO has USD -> must NOT cross-combine, fails closed to 2-level
    cross_state = {
        "run_id": "run-cross",
        "run_key": "key-run-cross",
        "tenant_id": "t-test",
        "transaction_id": "tx-cross",
        "context_hash": "hash-cross",
        "status": "awaiting_review",
        "decision": {"status": "ready_for_approval", "findings": [dict(VERIFIED_PASS)], "callback_checklist": [], "counts": {}},
        "context": {
            "invoice": {"total": {"value": 1000.0}},
            "po": {"total": {"value": 1000.0}, "currency": {"value": "USD"}},
        },
        "created_at": now(),
    }
    store.save(cross_state)
    r3 = submit_review(store, "run-cross", "t-test", "approve", "Alice", "step 1", principal=fm, policy=policy)
    assert r3["requires_two_level"] is True
    assert r3["approval_status"] == "pending_second_approval"


@pytest.mark.parametrize("_ac", ["AC-12"])
def test_ac12_submit_feedback_enforces_rbac_and_actor_id_even_without_policy(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-fb-rbac", context_hash="hash-fb-2")

    # Unknown role with policy=None -> must load default policy and deny
    bad_role = _make_principal(role="intern", actor_id="intern.x")
    with pytest.raises(ReviewForbiddenError) as exc_role:
        submit_feedback(store, "run-fb-rbac", "t-test", bad_role, "E01-01", "true_positive", "note")
    assert exc_role.value.code == "role_cannot_feedback"

    # Empty actor_id when not legacy_bypass -> must deny
    empty_actor = _make_principal(role="ap", actor_id="")
    with pytest.raises(ReviewForbiddenError) as exc_actor:
        submit_feedback(store, "run-fb-rbac", "t-test", empty_actor, "E01-01", "true_positive", "note")
    assert exc_actor.value.code == "missing_actor_id"

    # Role with can_feedback=False in custom policy -> must deny
    policy = load_approval_policy()
    no_fb_policy = policy.model_copy(
        update={
            "roles": {
                **policy.roles,
                "ap": policy.roles["ap"].model_copy(update={"can_feedback": False}),
            }
        }
    )
    ap = _make_principal(role="ap", actor_id="ap.lan")
    with pytest.raises(ReviewForbiddenError) as exc_cfg:
        submit_feedback(store, "run-fb-rbac", "t-test", ap, "E01-01", "true_positive", "note", policy=no_fb_policy)
    assert exc_cfg.value.code == "role_cannot_feedback"


@pytest.mark.parametrize("_ac", ["AC-11"])
def test_ac11_poc_payment_instruction_amount_and_unknown_currency_cannot_bypass_two_level(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    fm = _make_principal(role="finance_manager", actor_id="fm.alice")
    cfo = _make_principal(role="cfo", actor_id="cfo.bob")

    # PoC 1: invoice.total = 20,000 USD but payment_instruction.amount = 80,000 USD -> must require 2-level
    state_high_pi = {
        "run_id": "run-poc-high-pi",
        "run_key": "key-run-poc-high-pi",
        "tenant_id": "t-test",
        "transaction_id": "tx-poc-high-pi",
        "context_hash": "hash-poc-1",
        "status": "awaiting_review",
        "decision": {"status": "ready_for_approval", "findings": [dict(VERIFIED_PASS)], "callback_checklist": [], "counts": {}},
        "context": {
            "supplier_id": "sup-vn-01",
            "invoice": {"total": {"value": 20000.0}, "currency": {"value": "USD"}},
            "payment_instruction": {"amount": {"value": 80000.0}, "currency": {"value": "USD"}},
        },
        "created_at": now(),
    }
    store.save(state_high_pi)
    view1 = approval_view(store, state_high_pi, principal=fm, policy=policy)
    assert view1["requires_two_level"] is True
    assert view1["amount_usd"] == 80000.0

    r1 = submit_review(store, "run-poc-high-pi", "t-test", "approve", "Alice", "step 1", principal=fm, policy=policy)
    assert r1["approval_status"] == "pending_second_approval"
    assert r1["requires_two_level"] is True
    assert r1["amount_usd"] == 80000.0
    assert store.load("run-poc-high-pi", "t-test")["status"] == "pending_second_approval"

    # PoC 2: invoice.total = 20,000 USD but payment_instruction.currency = "XYZ" -> fail-closed 2-level
    state_xyz_pi = {
        "run_id": "run-poc-xyz-pi",
        "run_key": "key-run-poc-xyz-pi",
        "tenant_id": "t-test",
        "transaction_id": "tx-poc-xyz-pi",
        "context_hash": "hash-poc-2",
        "status": "awaiting_review",
        "decision": {"status": "ready_for_approval", "findings": [dict(VERIFIED_PASS)], "callback_checklist": [], "counts": {}},
        "context": {
            "supplier_id": "sup-vn-01",
            "invoice": {"total": {"value": 20000.0}, "currency": {"value": "USD"}},
            "payment_instruction": {"amount": {"value": 20000.0}, "currency": {"value": "XYZ"}},
        },
        "created_at": now(),
    }
    store.save(state_xyz_pi)
    view2 = approval_view(store, state_xyz_pi, principal=fm, policy=policy)
    assert view2["requires_two_level"] is True
    assert view2["unknown_currency"] is True

    r2 = submit_review(store, "run-poc-xyz-pi", "t-test", "approve", "Alice", "step 1", principal=fm, policy=policy)
    assert r2["approval_status"] == "pending_second_approval"
    assert r2["requires_two_level"] is True
    assert store.load("run-poc-xyz-pi", "t-test")["status"] == "pending_second_approval"

    # Distinct CFO completes step 2
    r2_cfo = submit_review(store, "run-poc-xyz-pi", "t-test", "approve", "Bob", "step 2", principal=cfo, policy=policy)
    assert r2_cfo["approval_status"] == "approved"


@pytest.mark.parametrize("_ac", ["AC-11"])
def test_ac11_reapprove_step1_same_context_hash_after_request_fix(_ac):
    store = RunStore(":memory:")
    policy = load_approval_policy()
    fm = _make_principal(role="finance_manager", actor_id="fm.alice")
    cfo = _make_principal(role="cfo", actor_id="cfo.bob")
    ap = _make_principal(role="ap", actor_id="ap.lan")

    _seed_run(store, run_id="run-fix-reapp", context_hash="hash-fix-1", amount=80000.0, currency="USD")

    # Step 1 by FM
    s1 = submit_review(store, "run-fix-reapp", "t-test", "approve", "Alice", "step 1", principal=fm, policy=policy)
    assert s1["approval_status"] == "pending_second_approval"
    assert s1["step_no"] == 1

    # Request fix invalidates step 1
    rf = submit_review(store, "run-fix-reapp", "t-test", "request_fix", "Lan", "double check docs", principal=ap, policy=policy)
    assert rf["action"] == "request_fix"
    assert store.load("run-fix-reapp", "t-test")["status"] == "fix_requested"

    # Re-approve step 1 on the SAME context_hash must succeed (not crash IntegrityError)
    s1_again = submit_review(store, "run-fix-reapp", "t-test", "approve", "Alice", "re-verified step 1", principal=fm, policy=policy)
    assert s1_again["approval_status"] == "pending_second_approval"
    assert s1_again["step_no"] == 1

    # Distinct CFO completes step 2 -> approved
    s2 = submit_review(store, "run-fix-reapp", "t-test", "approve", "Bob", "final step 2", principal=cfo, policy=policy)
    assert s2["approval_status"] == "approved"
    assert s2["step_no"] == 2
    assert store.load("run-fix-reapp", "t-test")["status"] == "approved"


@pytest.mark.parametrize("_ac", ["AC-05"])
def test_p0a_waiver_rules_snapshot_and_expiry(_ac):
    """S2-04 waiver: role, waivable rule, never critical, evidence, expiry, bound to snapshot."""
    store = RunStore(":memory:")
    policy = load_approval_policy()
    fm = _make_principal(role="finance_manager", actor_id="fm.alice")
    ctrl = _make_principal(role="controller", actor_id="ctrl.hoa")
    agent = _make_principal(principal_type="agent", role=None, actor_id="agent")
    waivable = {"rule_id": "SHP-002", "subject": "gross", "outcome": "warn", "severity": "warning"}
    fixed_only = {"rule_id": "DOC-023", "subject": "L1", "outcome": "warn", "severity": "warning"}
    _seed_run(store, run_id="r", decision_status="needs_review", findings=[waivable, fixed_only])
    k_w, k_f = finding_key(waivable), finding_key(fixed_only)

    for who, code in ((fm, "role_cannot_waive"), (agent, "agent_forbidden")):
        with pytest.raises(ReviewForbiddenError) as e:
            grant_waiver(store, "r", "t-test", who, k_w, "r", "ev", policy=policy)
        assert e.value.code == code
    for args, code in (((k_f, "r", "ev"), "not_waivable"), ((k_w, "r", ""), "missing_evidence"),
                       ((k_w, "", "ev"), "missing_reason"), (("X|y", "r", "ev"), "unknown_finding")):
        with pytest.raises(ReviewError) as e:
            grant_waiver(store, "r", "t-test", ctrl, *args, policy=policy)
        assert e.value.code == code
    with pytest.raises(ReviewError) as e:
        grant_waiver(store, "r", "t-test", ctrl, k_w, "r", "ev", expires_at="2999-01-01T00:00:00Z", policy=policy)
    assert e.value.code == "bad_expiry"

    grant_waiver(store, "r", "t-test", ctrl, k_w, "r", "ev", policy=policy)
    # the non-waivable finding still blocks approval
    with pytest.raises(ReviewError) as e:
        submit_review(store, "r", "t-test", "approve", "Alice", "n", [k_w, k_f], principal=fm, policy=policy)
    assert e.value.code == "needs_waiver" and k_f in str(e.value) and k_w not in str(e.value)

    # snapshot change voids the waiver
    _seed_run(store, run_id="r2", decision_status="needs_review", findings=[waivable])
    grant_waiver(store, "r2", "t-test", ctrl, k_w, "r", "ev", policy=policy)
    st = store.load("r2", "t-test")
    assert approval_view(store, st, principal=fm, policy=policy)["can_approve"] is True
    st["context_hash"] = "hash-v2"
    store.save(st)
    view = approval_view(store, store.load("r2", "t-test"), principal=fm, policy=policy)
    assert view["can_approve"] is False and view["block_reason"] == "needs_waiver"


@pytest.mark.parametrize("_ac", ["AC-07"])
def test_concurrent_approval_same_snapshot_has_one_winner(_ac):
    """S2-05: the loser of a race on the same snapshot gets a 409-style ReviewError, not a crash."""
    store = RunStore(":memory:")
    policy = load_approval_policy()
    _seed_run(store, run_id="race")
    # the other approver's step landed between our read and our insert
    store.add_approval_step("race", tenant_id="t-test", step_no=1, actor_id="fm.bob", role="finance_manager",
                            reviewer="Bob", context_hash="hash-v1")
    store.list_approval_steps = lambda *a, **k: []  # our stale read saw no step
    with pytest.raises(ReviewError) as e:
        submit_review(store, "race", "t-test", "approve", "Alice", None, [],
                      principal=_make_principal(), policy=policy)
    assert e.value.code == "concurrent_approval"
    assert store.load("race", "t-test")["status"] == "awaiting_review"
