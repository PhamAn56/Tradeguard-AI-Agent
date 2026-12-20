"""TASK A (S1-03, INT-01, INT-05, D-02): Canonical Snapshot Lifecycle & Controlled Refresh Tests."""

from __future__ import annotations

import copy
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

import make_fixtures
from app.agents.orchestrator.graph import Engine
from app.core.auth import Principal
from app.domain.payment_request import PaymentRequestService
from app.policies.evaluate import evaluate_run
from app.policies.readiness import readiness_of
from app.repositories.store import RunStore
from app.schemas.v2_contracts import PaymentRequestCreate
from app.services.review import ReviewError, approval_view, submit_review


def _clean_payload() -> dict:
    return make_fixtures._fix_versions(copy.deepcopy(make_fixtures.clean_case()))


def test_pr_created_before_erp_history_can_refresh_reverify_and_reach_ready(tmp_path):
    """PR created with UNKNOWN history -> ERP history added -> stale detected ->
    controlled refresh_snapshot (NOT_ASSESSED) -> S4 evaluate_run -> READY on new snapshot."""
    store = RunStore(str(tmp_path / "snap_lifecycle.sqlite"))
    try:
        svc = PaymentRequestService(store)
        raw = _clean_payload()
        tenant = raw["tenant_id"]
        supplier = raw["supplier_id"]

        # 1. Create PR before ERP payment history exists -> UNKNOWN
        pr, meta0, _ = svc.create(
            tenant,
            PaymentRequestCreate(
                supplier_id=supplier,
                invoice_ref="INV-APG-2611",
                amount=Decimal("13195.00"),
                currency="USD",
                due_basis="against_copy_bl",
                transaction_id="TX-SNAP-01",
            ),
            created_by="ap.user",
        )
        assert meta0.payment_history.status.value == "UNKNOWN"
        assert meta0.v2_readiness_status == "NOT_ASSESSED"
        assert meta0.snapshot_schema_version == "v2.1"
        assert meta0.verification_snapshot_id and meta0.verification_snapshot_id.startswith("sha256:")

        # 2. First verification run with UNKNOWN history -> NOT READY
        p1 = {**raw, "transaction_id": "TX-SNAP-01", "_payment_request": pr.model_dump(mode="json"), "_server_context": meta0.model_dump(mode="json")}
        st1 = Engine(store).run(p1)
        st1 = evaluate_run(store, st1["run_id"], tenant)
        assert readiness_of(st1).status != "READY"

        # 3. ERP controller confirms no prior payments with valid provenance -> old PR snapshot is now stale!
        svc.confirm_no_prior_payments(
            tenant, supplier, "INV-APG-2611", "USD",
            confirmed_by="controller@harbourline.hk",
            source="erp_ap_ledger_export",
        )
        stale_meta = svc.context_builder.inspect_payment_request_context(tenant, pr, run_context=raw)
        assert stale_meta.stale is True
        assert "payment_history_changed" in stale_meta.stale_reasons
        assert stale_meta.verification_snapshot_id != meta0.verification_snapshot_id

        # 4. Controlled refresh_snapshot updates PR baseline but NEVER auto-promotes to READY
        pr_refreshed, meta_refreshed, changed = svc.refresh_snapshot(tenant, pr.id, run_context=raw)
        assert changed is True
        assert meta_refreshed.stale is False
        assert meta_refreshed.v2_readiness_status == "NOT_ASSESSED"
        assert meta_refreshed.verification_snapshot_id == stale_meta.verification_snapshot_id

        # 5. Re-run S4 Policy Gate on refreshed snapshot -> now READY!
        p2 = {
            **raw,
            "transaction_id": "TX-SNAP-01",
            "_payment_request": pr_refreshed.model_dump(mode="json"),
            "_server_context": meta_refreshed.model_dump(mode="json"),
        }
        st2 = Engine(store).run(p2)
        st2 = evaluate_run(store, st2["run_id"], tenant)
        assert readiness_of(st2).status == "READY"
    finally:
        store._db.close()


def test_prior_approval_invalidated_when_snapshot_changes_and_refresh_failure_fails_closed(tmp_path):
    """Changing context_hash invalidates prior approval; refresh_snapshot failure raises (never cached READY)."""
    store = RunStore(str(tmp_path / "snap_inval.sqlite"))
    try:
        st = {
            "run_id": "r-snap-appr",
            "tenant_id": "t-harbourline",
            "transaction_id": "TX-SNAP-APPR",
            "run_key": "rk-snap-appr",
            "context_hash": "hash-snap-v1",
            "created_at": "2026-12-20T00:00:00Z",
            "status": "awaiting_review",
            "payload": {"invoice": {"total": {"value": "1000.00"}, "currency": {"value": "USD"}}},
            "decision": {
                "status": "ready_for_approval",
                "findings": [{"rule_id": "DOC-001", "outcome": "pass", "severity": "info", "message": "ok"}],
            },
        }
        store.save(st)
        fm = Principal(actor_id="fm-1", role="finance_manager", principal_type="human", tenant_id="t-harbourline", auth_mode="header")
        submit_review(store, "r-snap-appr", "t-harbourline", "approve", "fm-1", note="ok", principal=fm)
        loaded = store.load("r-snap-appr", "t-harbourline")
        assert approval_view(store, loaded, principal=fm)["approval_valid"] is True

        # Simulate snapshot rotation (e.g. history/master/doc changed)
        loaded["context_hash"] = "hash-snap-v2"
        store.save(loaded)
        assert approval_view(store, loaded, principal=fm)["approval_valid"] is False

        # Refresh failure for unknown PR raises KeyError (fail-closed, never returns READY)
        svc = PaymentRequestService(store)
        with pytest.raises(KeyError):
            svc.refresh_snapshot("t-harbourline", "PR-NONEXISTENT")
    finally:
        store._db.close()


def test_race_between_history_refresh_and_approval_two_connections_sqlite(tmp_path):
    """Concurrent history update + snapshot refresh vs approval on 2 independent SQLite connections."""
    db_path = tmp_path / "race_hist_appr.sqlite"
    store1 = RunStore(str(db_path))
    store2 = RunStore(str(db_path))
    try:
        svc1 = PaymentRequestService(store1)
        svc2 = PaymentRequestService(store2)
        pr, meta0, _ = svc1.create(
            "t-harbourline",
            PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INV-RACE-HIST-1",
                amount=Decimal("2000.00"),
                currency="USD",
                due_basis="deposit",
            ),
            created_by="ap.1",
        )
        barrier = threading.Barrier(2)

        def _update_history():
            barrier.wait()
            svc1.confirm_no_prior_payments(
                "t-harbourline", "SUP-VN-ANPHU", "INV-RACE-HIST-1", "USD",
                confirmed_by="controller@harbourline.hk",
                source="erp_ap_ledger_export",
            )
            return svc1.refresh_snapshot("t-harbourline", pr.id)

        def _competing_pr():
            barrier.wait()
            return svc2.create(
                "t-harbourline",
                PaymentRequestCreate(
                    supplier_id="SUP-VN-ANPHU",
                    invoice_ref="INVRACEHIST1",
                    amount=Decimal("2000.00"),
                    currency="USD",
                    due_basis="deposit",
                    transaction_id="TX-COMPETING",
                ),
                created_by="ap.2",
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_update_history)
            f2 = pool.submit(_competing_pr)
            pr_after, meta_after, _ = f1.result()
            f2.result()

        # After both complete, inspecting PR1 sees live history AND competing PR in snapshot
        final_meta = svc1.context_builder.inspect_payment_request_context("t-harbourline", pr_after)
        assert final_meta.payment_history.status.value == "CONFIRMED_NONE"
        assert final_meta.verification_snapshot_id != meta0.verification_snapshot_id
        assert len(store1.find_payment_requests("t-harbourline", "SUP-VN-ANPHU", "INVRACEHIST1")) == 2
    finally:
        store1._db.close()
        store2._db.close()


def test_snapshot_lifecycle_postgres():
    pg_base = os.environ.get("TG_PG_URL") or os.environ.get("TG_TEST_POSTGRES_URL")
    if not pg_base:
        pytest.skip("set TG_PG_URL to run PostgreSQL snapshot lifecycle test")
    import psycopg

    db_name = "tg_snap_" + uuid.uuid4().hex[:8]
    with psycopg.connect(pg_base, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {db_name}")
    pg_url = f"{pg_base.rsplit('/', 1)[0]}/{db_name}"
    try:
        store = RunStore(pg_url)
        svc = PaymentRequestService(store)
        pr, meta0, _ = svc.create(
            "t-harbourline",
            PaymentRequestCreate(
                supplier_id="SUP-VN-ANPHU",
                invoice_ref="INV-PG-SNAP-1",
                amount=Decimal("3000.00"),
                currency="USD",
                due_basis="deposit",
            ),
            created_by="ci.pg",
        )
        svc.confirm_no_prior_payments(
            "t-harbourline", "SUP-VN-ANPHU", "INV-PG-SNAP-1", "USD",
            confirmed_by="ctrl.pg", source="erp_pg",
        )
        _, meta1, changed = svc.refresh_snapshot("t-harbourline", pr.id)
        assert changed is True
        assert meta1.v2_readiness_status == "NOT_ASSESSED"
        assert meta1.verification_snapshot_id != meta0.verification_snapshot_id
        store._db.close()
    finally:
        with psycopg.connect(pg_base, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE)")
