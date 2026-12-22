"""S2-A: Harness control, structured 4-category error classification, ledger/snapshot/tenant
isolation, task deduplication, and server-side human confirmation."""

from __future__ import annotations

import copy
import json
from decimal import Decimal
from typing import Any

import pytest

import make_fixtures
from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.runtime.context import ExecutionContext
from app.core.auth import Principal
from app.core.config import load_approval_policy, load_harness_config
from app.domain.payment_request import PaymentRequestService
from app.harness.budget import BudgetCounter, Limits
from app.harness.dispatch import harnessed_dispatch
from app.harness.orchestrator import AgentHarness
from app.repositories.store import RunStore
from app.schemas.v2_contracts import PaymentRequestCreate
from app.services.review import ReviewForbiddenError
from app.services.s2_actions import confirm_proposal, proposal_key
from app.skills.registry.loader import active_skills
from app.tools.registry.case_tools import build_registry, build_workspace

MASTER_PHONE = "+84 28 3822 4410"


def _make_run_env(
    *,
    tenant_id: str | None = None,
    max_tool_calls: int = 20,
    max_steps: int = 20,
    snapshot_override: str | None = None,
    stale_flag: bool = False,
) -> tuple[RunStore, dict[str, Any], Any, ExecutionContext, AgentHarness, Any, Any, BudgetCounter]:
    store = RunStore(":memory:")
    raw = make_fixtures._fix_versions(copy.deepcopy(make_fixtures.clean_case()))
    if tenant_id is not None:
        raw["tenant_id"] = tenant_id
    # Trigger price mismatch so OBL-COM is open
    raw["invoice"]["lines"][1]["unit_price"]["value"] = "5.95"
    raw["invoice"]["lines"][1]["amount"]["value"] = "7140.00"
    raw["invoice"]["total"]["value"] = "13540.00"
    raw["payment_instruction"]["amount"]["value"] = "13540.00"

    eng = Engine(store=store, registry=default_registry(backoff_s=0))
    state = eng.run(raw)
    if not state.get("context_hash"):
        state["context_hash"] = "snap-initial-hash-v1"
        store.save(state)
    if stale_flag:
        state.setdefault("payload", {})["_server_context"] = {"stale": True}
        store.save(state)

    ws = build_workspace(
        state,
        store,
        extra_emails=[
            {
                "email_id": "em-s2a-1",
                "from": "buyer@harbourline.hk",
                "subject": "PO-HL-2026-118 price revision",
                "body": "Confirmed revised unit price 5.95 USD for SKU-2.",
            }
        ],
    )
    opens = ["OBL-COM"]
    eligible = {s.skill_id: s for s in active_skills(opens)}
    ec = ExecutionContext(
        tenant_id=state["tenant_id"],
        run_id=state["run_id"],
        transaction_id=state["transaction_id"],
        snapshot=snapshot_override if snapshot_override is not None else state["context_hash"],
        open_obligations=opens,
        eligible=eligible,
    )
    ec.activate("SKILL-008", "investigate OBL-COM")
    ws.exec_ctx = ec

    cfg = load_harness_config()
    cfg = cfg.model_copy(
        update={
            "budget": cfg.budget.model_copy(
                update={"max_tool_calls": max_tool_calls, "max_steps": max_steps}
            )
        }
    )
    harness = AgentHarness(cfg)
    session = harness.start_session(
        run_id=state["run_id"],
        tenant_id=state["tenant_id"],
        principal_type="agent",
        actor_id=f"agent:{ec.execution_id}",
        store=store,
    )
    budget = BudgetCounter(Limits.from_config(cfg))
    reg = build_registry()
    dispatch = harnessed_dispatch(
        harness, session, reg, ec.allowed, ws, budget, list(eligible)
    )
    return store, state, ws, ec, harness, session, dispatch, budget


def _parse_error(res) -> dict[str, Any]:
    assert res.ok is False
    assert isinstance(res.error, str) and res.error
    parsed = json.loads(res.error)
    for key in ("error_code", "category", "message", "remediation", "retryable"):
        assert key in parsed, f"missing structured key {key!r} in {parsed}"
    return parsed


# ---------------------------------------------------------------------------
# 1. Valid create_task
# ---------------------------------------------------------------------------


def test_s2a_create_task_valid():
    store, state, ws, ec, harness, session, dispatch, budget = _make_run_env()
    doc_id = state["context"]["invoice"]["doc_id"]
    res = dispatch(
        "create_task",
        {
            "owner_role": "merchandiser",
            "title": "Confirm revised unit price 5.95 USD and issue PO revision",
            "closes": "OBL-COM",
            "evidence_refs": [doc_id, "email:em-s2a-1"],
        },
    )
    assert res.ok is True, res.error
    assert res.denied is False
    assert res.output["recorded"] == "T1"
    assert len(ws.tasks) == 1
    assert ws.tasks[0]["closes"] == "OBL-COM"


# ---------------------------------------------------------------------------
# 2. Duplicate create_task (same proposal -> no duplicate task created)
# ---------------------------------------------------------------------------


def test_s2a_create_task_duplicate_proposal_does_not_create_duplicate():
    store, state, ws, ec, harness, session, dispatch, budget = _make_run_env()
    doc_id = state["context"]["invoice"]["doc_id"]
    args = {
        "owner_role": "merchandiser",
        "title": "Confirm revised unit price 5.95 USD",
        "closes": "OBL-COM",
        "evidence_refs": [doc_id, "email:em-s2a-1"],
    }
    first = dispatch("create_task", args)
    assert first.ok is True
    assert first.output["recorded"] == "T1"
    assert len(ws.tasks) == 1

    # Same proposal with reordered evidence_refs and extra whitespace
    second = dispatch(
        "create_task",
        {
            "owner_role": "merchandiser",
            "title": "  confirm  revised unit price 5.95 USD ",
            "closes": "OBL-COM",
            "evidence_refs": ["email:em-s2a-1", doc_id],
        },
    )
    assert second.ok is True
    assert second.output["recorded"] == "T1"
    assert second.output.get("deduplicated") is True
    assert len(ws.tasks) == 1


def test_s2a_create_task_dedup_matches_preexisting_workspace_task():
    store, state, ws, ec, harness, session, _, budget = _make_run_env()
    doc_id = state["context"]["invoice"]["doc_id"]
    # Pre-seed workspace with an existing task carrying runtime fields (task_id, skill_id, status)
    ws.tasks.append(
        {
            "task_id": "T1",
            "skill_id": "SKILL-008",
            "owner_role": "merchandiser",
            "title": "Confirm revised unit price 5.95 USD",
            "closes": "OBL-COM",
            "evidence_refs": [doc_id, "email:em-s2a-1"],
            "callback_phone": None,
            "status": "open",
        }
    )
    reg = build_registry()
    dispatch = harnessed_dispatch(harness, session, reg, ec.allowed, ws, budget, list(ec.eligible))
    res = dispatch(
        "create_task",
        {
            "owner_role": "merchandiser",
            "title": "Confirm revised unit price 5.95 USD",
            "closes": "OBL-COM",
            "evidence_refs": ["email:em-s2a-1", doc_id],
        },
    )
    assert res.ok is True
    assert res.output["recorded"] == "T1"
    assert res.output.get("deduplicated") is True
    assert len(ws.tasks) == 1


# ---------------------------------------------------------------------------
# 3. Invalid reference / fake ID -> invalid_reference (NEVER skill_allowlist_denied)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_args",
    [
        {
            "owner_role": "merchandiser",
            "title": "Check fake doc",
            "closes": "OBL-COM",
            "evidence_refs": ["FAKE-DOC-999"],
        },
        {
            "owner_role": "merchandiser",
            "title": "Check fake rule",
            "closes": "OBL-COM",
            "evidence_refs": ["DOC-999"],
        },
        {
            "owner_role": "merchandiser",
            "title": "Missing evidence refs",
            "closes": "OBL-COM",
            "evidence_refs": [],
        },
        {
            "owner_role": "merchandiser",
            "title": "Bad closes obligation",
            "closes": "OBL-NONEXISTENT",
            "evidence_refs": ["email:em-s2a-1"],
        },
        {
            "owner_role": "merchandiser",
            # missing required 'title' -> bad arguments
            "closes": "OBL-COM",
            "evidence_refs": ["email:em-s2a-1"],
        },
    ],
)
def test_s2a_create_task_invalid_reference_classified_correctly_zero_tasks(bad_args):
    store, state, ws, ec, harness, session, dispatch, budget = _make_run_env()
    res = dispatch("create_task", bad_args)
    err = _parse_error(res)
    assert err["category"] == "invalid_reference"
    assert err["error_code"] == "invalid_reference"
    assert err["error_code"] != "skill_allowlist_denied"
    assert "skill_allowlist_denied" not in res.error
    assert err["retryable"] is True
    assert len(ws.tasks) == 0

    audit_rows = store.list_harness_audit(state["run_id"], state["tenant_id"])
    tool_errors = [r for r in audit_rows if r["tool_name"] == "create_task" and not r["allowed"]]
    assert tool_errors
    assert tool_errors[-1]["reason_code"] == "invalid_reference"


@pytest.mark.parametrize("fake_ref", ["DOC-999", "FAKE-DOC-999", ""])
def test_s2a_propose_fact_invalid_source_ref_rejected_zero_facts(fake_ref):
    store, state, ws, ec, harness, session, dispatch, budget = _make_run_env()
    res = dispatch(
        "propose_fact",
        {
            "field_name": "unit_price",
            "value": "5.95",
            "source_ref": fake_ref,
            "rationale": "Claimed revision",
        },
    )
    err = _parse_error(res)
    assert err["category"] == "invalid_reference"
    assert err["error_code"] == "invalid_reference"
    assert "skill_allowlist_denied" not in res.error
    assert len(ws.facts) == 0


# ---------------------------------------------------------------------------
# 4. Cross-tenant isolation -> denied, zero leakage of other tenant's data
# ---------------------------------------------------------------------------


def test_s2a_cross_tenant_scope_and_reference_no_leakage():
    store, state, ws, ec, harness, session, dispatch, budget = _make_run_env(tenant_id="tenant-alpha")

    # Seed a completely separate tenant-beta run in the same store with secret doc_id
    secret_tenant = "tenant-beta-secret"
    secret_doc_id = "doc-secret-beta-88421"
    store.save(
        {
            "run_id": "run-beta-1",
            "run_key": "rk-beta-1",
            "tenant_id": secret_tenant,
            "transaction_id": "TX-BETA-1",
            "status": "awaiting_review",
            "context_hash": "hash-beta-1",
            "context": {"invoice": {"doc_id": secret_doc_id}},
            "created_at": state["created_at"],
        }
    )

    # 4a. Reference to another tenant's doc_id -> invalid_reference, zero leakage, 0 tasks
    res_ref = dispatch(
        "create_task",
        {
            "owner_role": "merchandiser",
            "title": "Inspect beta invoice",
            "closes": "OBL-COM",
            "evidence_refs": [secret_doc_id],
        },
    )
    err_ref = _parse_error(res_ref)
    assert err_ref["category"] == "invalid_reference"
    assert secret_tenant not in res_ref.error
    assert secret_doc_id not in res_ref.error
    assert len(ws.tasks) == 0

    # 4b. Attempting to override tenant_id in args -> permission_denied (scope_denied), 0 tasks
    res_arg = dispatch(
        "create_task",
        {
            "tenant_id": secret_tenant,
            "owner_role": "merchandiser",
            "title": "Cross-tenant task",
            "closes": "OBL-COM",
            "evidence_refs": ["email:em-s2a-1"],
        },
    )
    err_arg = _parse_error(res_arg)
    assert res_arg.denied is True
    assert err_arg["category"] == "permission_denied"
    assert err_arg["error_code"] == "scope_denied"
    assert secret_tenant not in res_arg.error
    assert len(ws.tasks) == 0

    # 4c. ExecutionContext tenant mismatch against harness session -> scope_denied, 0 tasks
    ws.exec_ctx.tenant_id = secret_tenant
    res_ctx = dispatch(
        "create_task",
        {
            "owner_role": "merchandiser",
            "title": "Mismatched exec_ctx",
            "closes": "OBL-COM",
            "evidence_refs": ["email:em-s2a-1"],
        },
    )
    err_ctx = _parse_error(res_ctx)
    assert res_ctx.denied is True
    assert err_ctx["category"] == "permission_denied"
    assert err_ctx["error_code"] == "scope_denied"
    assert secret_tenant not in res_ctx.error
    assert len(ws.tasks) == 0


# ---------------------------------------------------------------------------
# 5. Stale snapshot -> stale_snapshot, 0 tasks / 0 approvals
# ---------------------------------------------------------------------------


def test_s2a_create_task_stale_snapshot_from_store_and_flag():
    store, state, ws, ec, harness, session, dispatch, budget = _make_run_env()
    doc_id = state["context"]["invoice"]["doc_id"]

    # Simulate newer snapshot persisted in server store after agent started
    updated = store.load(state["run_id"], state["tenant_id"])
    updated["context_hash"] = "newer-server-snapshot-hash-v2"
    store.save(updated)

    res = dispatch(
        "create_task",
        {
            "owner_role": "merchandiser",
            "title": "Task on stale snapshot",
            "closes": "OBL-COM",
            "evidence_refs": [doc_id],
        },
    )
    err = _parse_error(res)
    assert err["category"] == "stale_snapshot"
    assert err["error_code"] == "stale_snapshot"
    assert err["retryable"] is False
    assert len(ws.tasks) == 0
    assert store.list_approval_steps(state["run_id"], state["tenant_id"], active_only=True) == []

    # Also verify _server_context.stale == True blocks with stale_snapshot
    store2, state2, ws2, _, _, _, dispatch2, _ = _make_run_env(stale_flag=True)
    doc_id2 = state2["context"]["invoice"]["doc_id"]
    res2 = dispatch2(
        "create_task",
        {
            "owner_role": "merchandiser",
            "title": "Task on flagged stale context",
            "closes": "OBL-COM",
            "evidence_refs": [doc_id2],
        },
    )
    err2 = _parse_error(res2)
    assert err2["category"] == "stale_snapshot"
    assert err2["error_code"] == "stale_snapshot"
    assert len(ws2.tasks) == 0


# ---------------------------------------------------------------------------
# 6. Agent calls approve / approve_payment -> permission_denied, 0 approvals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tool_name", ["approve", "approve_payment"])
def test_s2a_agent_cannot_call_approve_or_approve_payment(tool_name):
    store, state, ws, ec, harness, session, dispatch, budget = _make_run_env()
    res = dispatch(tool_name, {"run_id": state["run_id"]})
    err = _parse_error(res)
    assert res.denied is True
    assert err["category"] == "permission_denied"
    assert err["retryable"] is False
    assert store.list_approval_steps(state["run_id"], state["tenant_id"], active_only=True) == []
    assert store.load(state["run_id"], state["tenant_id"])["status"] != "approved"


# ---------------------------------------------------------------------------
# 7. Budget exceeded -> budget_exceeded
# ---------------------------------------------------------------------------


def test_s2a_budget_exceeded_returns_structured_error_and_stops():
    store, state, ws, ec, harness, session, dispatch, budget = _make_run_env(max_tool_calls=1)
    assert dispatch("read_ledger", {}).ok is True

    doc_id = state["context"]["invoice"]["doc_id"]
    res = dispatch(
        "create_task",
        {
            "owner_role": "merchandiser",
            "title": "Should be blocked by budget",
            "closes": "OBL-COM",
            "evidence_refs": [doc_id],
        },
    )
    err = _parse_error(res)
    assert err["category"] == "budget_exceeded"
    assert err["error_code"] == "budget_exceeded"
    assert err["retryable"] is False
    assert budget.forced is not None and budget.forced.startswith("harness:")
    assert len(ws.tasks) == 0


# ---------------------------------------------------------------------------
# 8. Human confirm (s2_actions.confirm_proposal): server RBAC + new snapshot + reverify
# ---------------------------------------------------------------------------


def test_s2a_human_confirm_server_rbac_new_snapshot_and_reverify():
    store = RunStore(":memory:")
    policy = load_approval_policy()
    raw = make_fixtures._fix_versions(copy.deepcopy(make_fixtures.clean_case()))
    tenant = raw["tenant_id"]
    supplier = raw["supplier_id"]

    # Price mismatch on invoice line 1 (5.50 -> 5.95)
    raw["invoice"]["lines"][1]["unit_price"]["value"] = "5.95"
    raw["invoice"]["lines"][1]["amount"]["value"] = "7140.00"
    raw["invoice"]["total"]["value"] = "13540.00"
    raw["payment_instruction"]["amount"]["value"] = "13540.00"
    sku = raw["po"]["lines"][1]["sku"]
    raw["_emails"] = [
        {
            "email_id": "em-confirm-1",
            "from": "buyer@harbourline.hk",
            "subject": "PO price update",
            "body": f"Confirmed unit price 5.95 USD for {sku}.",
        }
    ]

    svc = PaymentRequestService(store)
    svc.confirm_no_prior_payments(
        tenant,
        supplier,
        "INV-APG-2611",
        "USD",
        confirmed_by="controller@harbourline.hk",
        source="erp_ap_ledger_export",
    )
    pr, meta0, _ = svc.create(
        tenant,
        PaymentRequestCreate(
            supplier_id=supplier,
            invoice_ref="INV-APG-2611",
            amount=Decimal("13540.00"),
            currency="USD",
            due_basis="against_copy_bl",
            transaction_id=raw["transaction_id"],
        ),
        created_by="ap.user",
    )
    raw["_payment_request"] = pr.model_dump(mode="json")
    raw["_server_context"] = meta0.model_dump(mode="json")

    from app.policies.evaluate import evaluate_run

    eng = Engine(store=store, registry=default_registry(backoff_s=0))
    state = eng.run(raw)
    state = evaluate_run(store, state["run_id"], tenant)
    old_hash = state["context_hash"]
    sku = raw["po"]["lines"][1]["sku"]
    fact = {
        "fact_id": "F1",
        "field": "unit_price",
        "value": "5.95",
        "subject": sku,
        "source_ref": "email:em-confirm-1",
        "doc_id": raw["po"]["doc_id"],
        "doc_revision": raw["po"]["version"],
        "rationale": "Confirmed by merchandiser email",
    }
    state["agent_v2"] = {"round": 1, "facts": [fact]}
    store.save(state)
    key = proposal_key(state, fact)
    body = {"fact_id": "F1", "key": key, "reason": "Verified against buyer email", "reviewer": "ctl.one"}

    # 8a. Agent principal is forbidden -> zero DB mutations
    agent_p = Principal("agent", "controller", "agent:1", tenant, "strict")
    with pytest.raises(ReviewForbiddenError) as exc_agent:
        confirm_proposal(store, copy.deepcopy(state), agent_p, body, policy)
    assert exc_agent.value.code == "agent_forbidden"
    assert store.load(state["run_id"], tenant)["context_hash"] == old_hash

    # 8b. AP role lacks can_confirm_trusted_data -> forbidden, zero DB mutations
    ap_p = Principal("human", "ap", "ap.one", tenant, "strict")
    with pytest.raises(ReviewForbiddenError) as exc_ap:
        confirm_proposal(store, copy.deepcopy(state), ap_p, body, policy)
    assert exc_ap.value.code == "controller_role_required"
    assert store.load(state["run_id"], tenant)["context_hash"] == old_hash

    # 8c. Controller from another tenant -> forbidden, zero DB mutations
    other_tenant_ctl = Principal("human", "controller", "ctl.other", "tenant-other", "strict")
    with pytest.raises(ReviewForbiddenError) as exc_tenant:
        confirm_proposal(store, copy.deepcopy(state), other_tenant_ctl, body, policy)
    assert exc_tenant.value.code == "tenant_mismatch"
    assert store.load(state["run_id"], tenant)["context_hash"] == old_hash

    # 8d. Authorized human controller -> creates new snapshot and re-verifies
    ctl_p = Principal("human", "controller", "ctl.one", tenant, "strict")
    result = confirm_proposal(store, store.load(state["run_id"], tenant), ctl_p, body, policy)
    reloaded = store.load(state["run_id"], tenant)
    assert reloaded["context_hash"] != old_hash
    assert reloaded["payload"]["_server_context"]["verification_snapshot_id"] != meta0.verification_snapshot_id
    assert len(reloaded.get("confirmed_proposals") or []) == 1
    assert reloaded["status"] == "awaiting_review"
    assert "decision" in result
