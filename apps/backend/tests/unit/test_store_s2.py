"""Unit tests for Task T4: RunStore S2 persistence extensions.

Covers AC-07, AC-08, AC-09, AC-11, AC-12, AC-15.
"""

from __future__ import annotations

import sqlite3

import pytest

from app.harness.audit import HarnessAuditLogger
from app.repositories.store import RunStore, now


def _seed_run(
    store: RunStore,
    *,
    run_id: str = "run-001",
    tenant_id: str = "tenant-a",
    transaction_id: str = "tx-001",
    context_hash: str = "ctx-hash-v1",
    status: str = "awaiting_review",
) -> dict:
    state = {
        "run_id": run_id,
        "run_key": f"key-{run_id}",
        "tenant_id": tenant_id,
        "transaction_id": transaction_id,
        "context_hash": context_hash,
        "status": status,
        "created_at": now(),
    }
    store.save(state)
    return state


# ---------------------------------------------------------------------------
# AC-08: harness_audit CRUD, defense-in-depth redaction, HarnessAuditLogger compat
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-08"])
def test_harness_audit_crud_and_defense_in_depth_redaction(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-aud-1", tenant_id="tenant-a")

    raw_event = {
        "session_id": "hs-001",
        "principal_type": "agent",
        "role": None,
        "actor_id": "agent",
        "event_type": "tool_call",
        "tool_name": "payment_check",
        "allowed": False,
        "reason_code": "forbidden_action",
        "duration_ms": 14,
        "detail": {
            "account_number": "12345678908899",
            "iban": "DE89370400440532013000",
            "api_key": "sk-supersecretkey123456",
            "note": "Authorization: Bearer my-secret-token-xyz for account 998877665544",
        },
    }

    stored = store.add_harness_audit("run-aud-1", raw_event, tenant_id="tenant-a")
    assert stored["seq"] == 1
    assert stored["allowed"] is False
    assert stored["detail"]["account_number"] == "****8899"
    assert stored["detail"]["iban"] == "****3000"
    assert stored["detail"]["api_key"] == "[REDACTED]"
    assert "my-secret-token-xyz" not in stored["detail"]["note"]
    assert "998877665544" not in stored["detail"]["note"]
    assert "****5544" in stored["detail"]["note"]

    rows = store.list_harness_audit("run-aud-1", tenant_id="tenant-a")
    assert len(rows) == 1
    assert rows[0]["event_type"] == "tool_call"
    assert rows[0]["tool_name"] == "payment_check"
    assert rows[0]["allowed"] is False
    assert rows[0]["detail"]["account_number"] == "****8899"
    assert rows[0]["detail"]["api_key"] == "[REDACTED]"


@pytest.mark.parametrize("_ac", ["AC-08"])
def test_harness_audit_logger_integration_with_store(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-aud-2", tenant_id="tenant-a")

    logger = HarnessAuditLogger(
        session_id="hs-int-1", run_id="run-aud-2", tenant_id="tenant-a", store=store
    )
    logger.record(
        event_type="guardrail_alert",
        principal_type="agent",
        tool_name="read_doc",
        allowed=True,
        reason_code="prompt_injection_detected",
        duration_ms=5,
        detail={"token": "tg_live_secret999999", "beneficiary_account": "445566778899"},
    )

    rows = store.list_harness_audit("run-aud-2", tenant_id="tenant-a")
    assert len(rows) == 1
    assert rows[0]["session_id"] == "hs-int-1"
    assert rows[0]["reason_code"] == "prompt_injection_detected"
    assert rows[0]["detail"]["token"] == "[REDACTED]"
    assert rows[0]["detail"]["beneficiary_account"] == "****8899"

    # Fail-closed when logger omits tenant_id against real RunStore
    unscoped_logger = HarnessAuditLogger(session_id="hs-int-2", run_id="run-aud-2", store=store)
    with pytest.raises(TypeError):
        unscoped_logger.record(event_type="tool_call", principal_type="agent", allowed=True)


@pytest.mark.parametrize("_ac", ["AC-08"])
def test_harness_audit_blocks_cross_tenant_access(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-aud-3", tenant_id="tenant-a")

    with pytest.raises(PermissionError):
        store.add_harness_audit(
            "run-aud-3",
            {"event_type": "tool_call", "principal_type": "agent", "allowed": True},
            tenant_id="tenant-b",
        )

    with pytest.raises(PermissionError):
        store.list_harness_audit("run-aud-3", tenant_id="tenant-b")


# ---------------------------------------------------------------------------
# AC-11 & AC-07: approval_steps CRUD, 2-level flow, context_hash invalidation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-11"])
def test_approval_steps_two_level_crud_and_tenant_isolation(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-app-1", tenant_id="tenant-a", context_hash="hash-v1")

    s1 = store.add_approval_step(
        "run-app-1",
        step_no=1,
        actor_id="alice.fm",
        role="finance_manager",
        reviewer="Alice FM",
        decision="approve",
        context_hash="hash-v1",
        note="Step 1 verified",
        tenant_id="tenant-a",
    )
    assert s1["step_no"] == 1
    assert s1["status"] == "active"
    assert s1["actor_id"] == "alice.fm"

    s2 = store.add_approval_step(
        "run-app-1",
        step_no=2,
        actor_id="bob.cfo",
        role="cfo",
        reviewer="Bob CFO",
        decision="approve",
        context_hash="hash-v1",
        note="Step 2 final approval",
        tenant_id="tenant-a",
    )
    assert s2["step_no"] == 2
    assert s2["status"] == "active"

    steps = store.list_approval_steps("run-app-1", tenant_id="tenant-a")
    assert [s["step_no"] for s in steps] == [1, 2]
    assert [s["role"] for s in steps] == ["finance_manager", "cfo"]

    # Cross-tenant read/write blocked
    with pytest.raises(PermissionError):
        store.list_approval_steps("run-app-1", tenant_id="tenant-b")
    with pytest.raises(PermissionError):
        store.add_approval_step(
            "run-app-1",
            step_no=1,
            actor_id="eve",
            role="cfo",
            reviewer="Eve",
            context_hash="hash-v1",
            tenant_id="tenant-b",
        )


@pytest.mark.parametrize("_ac", ["AC-07"])
def test_invalidate_approval_steps_on_context_hash_change(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-inv-1", tenant_id="tenant-a", context_hash="hash-v1")

    store.add_approval_step(
        "run-inv-1",
        step_no=1,
        actor_id="alice.fm",
        role="finance_manager",
        reviewer="Alice FM",
        context_hash="hash-v1",
        tenant_id="tenant-a",
    )

    # Cross-tenant invalidation blocked
    with pytest.raises(PermissionError):
        store.invalidate_approval_steps("run-inv-1", tenant_id="tenant-b")

    # Context hash changes to hash-v2 -> old step invalidated
    count = store.invalidate_approval_steps(
        "run-inv-1", tenant_id="tenant-a", except_context_hash="hash-v2"
    )
    assert count == 1

    active = store.list_approval_steps("run-inv-1", tenant_id="tenant-a", active_only=True)
    assert active == []

    all_steps = store.list_approval_steps("run-inv-1", tenant_id="tenant-a")
    assert len(all_steps) == 1
    assert all_steps[0]["status"] == "invalidated"

    # New approval on hash-v2 is active alongside historical invalidated hash-v1
    store.add_approval_step(
        "run-inv-1",
        step_no=1,
        actor_id="alice.fm",
        role="finance_manager",
        reviewer="Alice FM",
        context_hash="hash-v2",
        tenant_id="tenant-a",
    )
    active_v2 = store.list_approval_steps(
        "run-inv-1", tenant_id="tenant-a", active_only=True, context_hash="hash-v2"
    )
    assert len(active_v2) == 1
    assert active_v2[0]["context_hash"] == "hash-v2"


# ---------------------------------------------------------------------------
# AC-09: trusted_confirmations CRUD & tenant isolation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-09"])
def test_trusted_confirmations_crud_and_tenant_isolation(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-tc-1", tenant_id="tenant-a", context_hash="hash-tc-1")

    rec = store.add_trusted_confirmation(
        "run-tc-1",
        actor_id="ctrl.linh",
        role="controller",
        field_name="beneficiary_account",
        reason="Verified via signed bank letter and callback",
        evidence_ref="CALL-2026-091",
        context_hash="hash-tc-1",
        reviewer="Linh Controller",
        supplier_id="SUP-VN-01",
        tenant_id="tenant-a",
    )
    assert rec["seq"] == 1
    assert rec["role"] == "controller"
    assert rec["field_name"] == "beneficiary_account"
    assert rec["evidence_ref"] == "CALL-2026-091"

    rows = store.list_trusted_confirmations("run-tc-1", tenant_id="tenant-a")
    assert len(rows) == 1
    assert rows[0]["actor_id"] == "ctrl.linh"
    assert rows[0]["context_hash"] == "hash-tc-1"

    with pytest.raises(PermissionError):
        store.add_trusted_confirmation(
            "run-tc-1",
            actor_id="ctrl.other",
            role="controller",
            field_name="beneficiary_account",
            reason="Unauthorized tenant",
            context_hash="hash-tc-1",
            tenant_id="tenant-b",
        )
    with pytest.raises(PermissionError):
        store.list_trusted_confirmations("run-tc-1", tenant_id="tenant-b")


# ---------------------------------------------------------------------------
# AC-12: review_feedback CRUD & tenant isolation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-12"])
def test_review_feedback_crud_and_tenant_isolation(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-fb-1", tenant_id="tenant-a", context_hash="hash-fb-1")

    fb = store.add_review_feedback(
        "run-fb-1",
        finding_id="F-DOC-01",
        verdict="false_positive",
        note="Minor OCR spacing issue on invoice line 2",
        actor_id="ap.minh",
        role="ap",
        reviewer="Minh AP",
        context_hash="hash-fb-1",
        tenant_id="tenant-a",
    )
    assert fb["seq"] == 1
    assert fb["finding_id"] == "F-DOC-01"
    assert fb["verdict"] == "false_positive"

    rows = store.list_review_feedback("run-fb-1", tenant_id="tenant-a")
    assert len(rows) == 1
    assert rows[0]["actor_id"] == "ap.minh"
    assert rows[0]["role"] == "ap"
    assert rows[0]["context_hash"] == "hash-fb-1"

    with pytest.raises(PermissionError):
        store.add_review_feedback(
            "run-fb-1",
            finding_id="F-DOC-01",
            verdict="true_positive",
            actor_id="ap.other",
            role="ap",
            context_hash="hash-fb-1",
            tenant_id="tenant-b",
        )
    with pytest.raises(PermissionError):
        store.list_review_feedback("run-fb-1", tenant_id="tenant-b")


# ---------------------------------------------------------------------------
# AC-15: V1 backward compatibility & SQLite file persistence
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-15"])
def test_v1_backward_compatibility_and_file_persistence(_ac, tmp_path):
    db_path = str(tmp_path / "s2_store.sqlite")
    store = RunStore(db_path)
    _seed_run(store, run_id="run-v1-compat", tenant_id="tenant-a", context_hash="hash-v1")

    # V1 methods remain intact
    store.add_step("run-v1-compat", "ingest", True, tool="ingest", duration_ms=10)
    store.add_review("run-v1-compat", "approve", "Alice", "OK", "hash-v1", [])
    store.put_file("tenant-a", "sha-1", "application/pdf", "inv.pdf", b"%PDF-1.4")
    store.set_task("run-v1-compat", "T-1", "done", "checked", "Alice")
    store.set_check("run-v1-compat", 0, True, "Alice")

    # S2 data persisted alongside V1 data
    store.add_approval_step(
        "run-v1-compat",
        step_no=1,
        actor_id="alice",
        role="finance_manager",
        reviewer="Alice",
        context_hash="hash-v1",
        tenant_id="tenant-a",
    )
    store.add_review_feedback(
        "run-v1-compat",
        finding_id="F-1",
        verdict="true_positive",
        actor_id="alice",
        role="finance_manager",
        context_hash="hash-v1",
        tenant_id="tenant-a",
    )

    # Reopen from disk
    reopened = RunStore(db_path)
    assert reopened.load("run-v1-compat", "tenant-a")["status"] == "awaiting_review"
    assert len(reopened.trace("run-v1-compat")) == 1
    assert len(reopened.reviews("run-v1-compat")) == 1
    assert reopened.get_file("tenant-a", "sha-1")["data"] == b"%PDF-1.4"
    assert reopened.task_state("run-v1-compat")["T-1"]["status"] == "done"
    assert reopened.checklist_state("run-v1-compat")[0]["done"] is True
    assert len(reopened.list_approval_steps("run-v1-compat", tenant_id="tenant-a")) == 1
    assert len(reopened.list_review_feedback("run-v1-compat", tenant_id="tenant-a")) == 1


# ---------------------------------------------------------------------------
# Security & validation edge cases (tenant_id fail-closed, immutability, redaction)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-08", "AC-09", "AC-11", "AC-12"])
@pytest.mark.parametrize("bad_tenant", [None, "", "   "])
def test_s2_methods_reject_empty_or_none_tenant_id(_ac, bad_tenant):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-val-1", tenant_id="tenant-a", context_hash="hash-val-1")

    with pytest.raises(ValueError):
        store.add_harness_audit("run-val-1", {"event_type": "x"}, tenant_id=bad_tenant)
    with pytest.raises(ValueError):
        store.list_harness_audit("run-val-1", bad_tenant)
    with pytest.raises(ValueError):
        store.add_approval_step(
            "run-val-1",
            tenant_id=bad_tenant,
            step_no=1,
            actor_id="a",
            role="cfo",
            reviewer="A",
            context_hash="hash-val-1",
        )
    with pytest.raises(ValueError):
        store.list_approval_steps("run-val-1", bad_tenant)
    with pytest.raises(ValueError):
        store.invalidate_approval_steps("run-val-1", bad_tenant)
    with pytest.raises(ValueError):
        store.add_trusted_confirmation(
            "run-val-1",
            tenant_id=bad_tenant,
            actor_id="c",
            role="controller",
            field_name="bank_account",
            reason="ok",
            context_hash="hash-val-1",
        )
    with pytest.raises(ValueError):
        store.list_trusted_confirmations("run-val-1", bad_tenant)
    with pytest.raises(ValueError):
        store.add_review_feedback(
            "run-val-1",
            tenant_id=bad_tenant,
            finding_id="F-1",
            verdict="true_positive",
            actor_id="ap",
            role="ap",
            context_hash="hash-val-1",
        )
    with pytest.raises(ValueError):
        store.list_review_feedback("run-val-1", bad_tenant)


@pytest.mark.parametrize("_ac", ["AC-11"])
def test_approval_step_validation_and_no_silent_overwrite(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-val-2", tenant_id="tenant-a", context_hash="hash-val-2")

    with pytest.raises(ValueError):
        store.add_approval_step(
            "run-val-2",
            tenant_id="tenant-a",
            step_no=0,
            actor_id="a",
            role="finance_manager",
            reviewer="A",
            context_hash="hash-val-2",
        )

    with pytest.raises(ValueError):
        store.add_approval_step(
            "run-val-2",
            tenant_id="tenant-a",
            step_no=1,
            actor_id="a",
            role="finance_manager",
            reviewer="A",
            context_hash="hash-val-2",
            status="pending",
        )

    store.add_approval_step(
        "run-val-2",
        tenant_id="tenant-a",
        step_no=1,
        actor_id="alice",
        role="finance_manager",
        reviewer="Alice",
        context_hash="hash-val-2",
    )
    # Duplicate (run_id, step_no, context_hash) must raise IntegrityError instead of overwriting
    with pytest.raises(sqlite3.IntegrityError):
        store.add_approval_step(
            "run-val-2",
            tenant_id="tenant-a",
            step_no=1,
            actor_id="mallory",
            role="cfo",
            reviewer="Mallory",
            context_hash="hash-val-2",
        )


@pytest.mark.parametrize("_ac", ["AC-08"])
def test_redaction_in_trusted_confirmations_approval_steps_and_feedback(_ac):
    store = RunStore(":memory:")
    _seed_run(store, run_id="run-red-1", tenant_id="tenant-a", context_hash="hash-red-1")

    step = store.add_approval_step(
        "run-red-1",
        tenant_id="tenant-a",
        step_no=1,
        actor_id="alice",
        role="finance_manager",
        reviewer="Alice",
        context_hash="hash-red-1",
        note="Verified account 12345678908899 with Bearer secret-token-abc",
    )
    assert "12345678908899" not in step["note"]
    assert "****8899" in step["note"]
    assert "secret-token-abc" not in step["note"]
    assert "[REDACTED]" in step["note"]

    conf = store.add_trusted_confirmation(
        "run-red-1",
        tenant_id="tenant-a",
        actor_id="ctrl",
        role="controller",
        field_name="beneficiary_account",
        reason="Confirmed IBAN DE89370400440532013000 via callback",
        evidence_ref="Callback ref token=sk-live-secret12345",
        evidence={"account_number": "998877665544", "api_key": "sk-secret999999"},
        context_hash="hash-red-1",
    )
    assert "DE89370400440532013000" not in conf["reason"]
    assert "****3000" in conf["reason"]
    assert "sk-live-secret12345" not in conf["evidence_ref"]
    assert "[REDACTED]" in conf["evidence_ref"]
    assert conf["evidence"]["account_number"] == "****5544"
    assert conf["evidence"]["api_key"] == "[REDACTED]"

    fb = store.add_review_feedback(
        "run-red-1",
        tenant_id="tenant-a",
        finding_id="F-1",
        verdict="false_positive",
        actor_id="ap.user",
        role="ap",
        context_hash="hash-red-1",
        note="OCR misread account 112233445566; api_key=sk-feedbacksecret99",
    )
    assert "112233445566" not in fb["note"]
    assert "****5566" in fb["note"]
    assert "sk-feedbacksecret99" not in fb["note"]
    assert "[REDACTED]" in fb["note"]


@pytest.mark.parametrize("_ac", ["AC-15"])
def test_store_concurrent_reads_thread_safe(_ac, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    store = RunStore(str(tmp_path / "concurrent.sqlite"))
    for i in range(10):
        _seed_run(store, run_id=f"run-conc-{i}", tenant_id="tenant-a", transaction_id=f"tx-{i}")
        store.add_harness_audit(
            f"run-conc-{i}",
            {"event_type": "tool_executed", "principal_type": "agent", "allowed": True},
            tenant_id="tenant-a",
        )

    def _worker(idx: int) -> int:
        rid = f"run-conc-{idx % 10}"
        loaded = store.load(rid, "tenant-a")
        assert loaded is not None and loaded["run_id"] == rid
        runs = store.list_runs("tenant-a")
        assert len(runs) == 10
        audits = store.list_harness_audit(rid, "tenant-a")
        assert len(audits) >= 1
        return idx

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_worker, range(80)))
    assert len(results) == 80
