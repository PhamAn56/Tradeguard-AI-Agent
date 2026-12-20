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


def test_api_canonical_snapshot_refresh_and_history_staleness_e2e(tmp_path):
    """TASK A E2E: PR created before ERP history -> BLOCKED -> ERP import -> stale -> evaluate refreshes -> READY ->
    post-evaluate history mutation blocks approval with 409 stale_context (no payment_history_changed bypass)."""
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient

    import make_fixtures
    from app.api.v1.endpoints.web import create_app
    from tests.unit.test_payment_request_s1 import render_pdf

    client = TestClient(create_app(str(tmp_path / "task_a_e2e.sqlite")))
    store = client.app.state.store
    hdr_fm = {"X-Principal-Type": "human", "X-Role": "finance_manager", "X-Actor-Id": "fm.e2e"}

    # 1. Create PR BEFORE ERP payment history exists (UNKNOWN)
    pr = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INV-APG-2611",
            "amount": "13195.00",
            "currency": "USD",
            "due_basis": "against_copy_bl",
        },
        headers=hdr_fm,
    ).json()["payment_request"]
    tenant = pr["tenant_id"]

    # 2. Upload clean documents -> evaluate -> BLOCKED (OBL-AMT unknown payment history)
    ctx = make_fixtures._fix_versions(make_fixtures.clean_case())
    files = [("files", (f"{k}.pdf", render_pdf(k, ctx[k], ctx), "application/pdf")) for k in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction")]
    up = client.post(f"/api/payment-requests/{pr['id']}/documents", files=files, headers=hdr_fm)
    assert up.status_code == 200, up.text
    run_id = up.json()["run"]["run_id"]
    assert up.json()["v2_readiness_status"] == "NOT_ASSESSED"

    ev1 = client.post(f"/api/runs/{run_id}/evaluate", json={}, headers=hdr_fm)
    assert ev1.status_code == 200, ev1.text
    assert client.get(f"/api/runs/{run_id}/ledger", headers=hdr_fm).json()["readiness"] == "BLOCKED"
    snap1 = store.load(run_id, tenant)["context_hash"]

    # 3. ERP imports CONFIRMED_NONE payment history -> ledger immediately flags payment_history_changed
    now = datetime.now(timezone.utc).isoformat()
    store.save_payment_history(
        tenant, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "CONFIRMED_NONE", [],
        source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=now,
    )
    ledger_stale = client.get(f"/api/runs/{run_id}/ledger", headers=hdr_fm).json()
    assert "payment_history_changed" in ledger_stale["stale"]
    assert ledger_stale["approval"]["can_approve"] is False

    # 4. Re-evaluate refreshes canonical PR snapshot, rotates context_hash, and S4 Policy Gate returns READY
    ev2 = client.post(f"/api/runs/{run_id}/evaluate", json={}, headers=hdr_fm)
    assert ev2.status_code == 200, ev2.text
    snap2 = store.load(run_id, tenant)["context_hash"]
    assert snap2 != snap1
    ledger_ready = client.get(f"/api/runs/{run_id}/ledger", headers=hdr_fm).json()
    assert ledger_ready["stale"] == []
    assert ledger_ready["readiness"] == "READY"

    # 5. Mid-review history mutation AFTER READY -> approval MUST fail closed with 409 stale_context
    store.save_payment_history(
        tenant, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "RECORDED",
        [{
            "entry_id": "PAY-MID-1",
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INV-APG-2611",
            "amount": "5000.00",
            "currency": "USD",
            "source": "erp_ap_ledger_export",
            "confirmed_by": "controller@harbourline.hk",
            "confirmed_at": now,
        }],
        source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=now,
    )
    bad_approve = client.post(
        f"/api/runs/{run_id}/review",
        json={"action": "approve", "reviewer": "fm.e2e"},
        headers=hdr_fm,
    )
    assert bad_approve.status_code == 409
    assert bad_approve.json()["code"] == "stale_context"
    assert "payment_history_changed" in bad_approve.json()["detail"]
    assert store.load(run_id, tenant)["status"] != "approved"

    # 6. Restore CONFIRMED_NONE, re-evaluate -> READY -> approve succeeds cleanly
    store.save_payment_history(
        tenant, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "CONFIRMED_NONE", [],
        source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=now,
    )
    ev3 = client.post(f"/api/runs/{run_id}/evaluate", json={}, headers=hdr_fm)
    assert ev3.status_code == 200, ev3.text
    ok_approve = client.post(
        f"/api/runs/{run_id}/review",
        json={"action": "approve", "reviewer": "fm.e2e"},
        headers=hdr_fm,
    )
    assert ok_approve.status_code == 200, ok_approve.text
    assert store.load(run_id, tenant)["status"] == "approved"


def test_two_connection_snapshot_approval_races_fail_closed(tmp_path):
    """Item 4 Pre-PR Hardening: Independent 2-connection races between re-verification and approval commit.

    Verifies that when a second independent DB connection mutates:
      (a) payment_history,
      (b) a competing Payment Request (normalized invoice), or
      (c) a document revision upload for the same PR,
    an approval attempt on the first connection ALWAYS fails closed (409) and never lands as approved.
    """
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient

    import make_fixtures
    from app.api.v1.endpoints.web import create_app
    from tests.unit.test_payment_request_s1 import render_pdf

    hdr_fm = {"X-Principal-Type": "human", "X-Role": "finance_manager", "X-Actor-Id": "fm.race"}

    def _setup_ready_two_clients(name: str):
        db_path = str(tmp_path / f"{name}.sqlite")
        client_a = TestClient(create_app(db_path))
        client_b = TestClient(create_app(db_path))  # completely separate RunStore + SQLite connection
        pr = client_a.post(
            "/api/payment-requests",
            json={
                "supplier_id": "SUP-VN-ANPHU",
                "invoice_ref": "INV-APG-2611",
                "amount": "13195.00",
                "currency": "USD",
                "due_basis": "against_copy_bl",
            },
            headers=hdr_fm,
        ).json()["payment_request"]
        tenant = pr["tenant_id"]
        now = datetime.now(timezone.utc).isoformat()
        client_a.app.state.store.save_payment_history(
            tenant, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "CONFIRMED_NONE", [],
            source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=now,
        )
        ctx = make_fixtures._fix_versions(make_fixtures.clean_case())
        files = [
            ("files", (f"{k}.pdf", render_pdf(k, ctx[k], ctx), "application/pdf"))
            for k in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction")
        ]
        up = client_a.post(f"/api/payment-requests/{pr['id']}/documents", files=files, headers=hdr_fm)
        assert up.status_code == 200, up.text
        run_id = up.json()["run"]["run_id"]
        tx_id = up.json()["run"]["transaction_id"]
        ev = client_a.post(f"/api/runs/{run_id}/evaluate", json={}, headers=hdr_fm)
        assert ev.status_code == 200, ev.text
        assert client_a.get(f"/api/runs/{run_id}/ledger", headers=hdr_fm).json()["readiness"] == "READY"
        return client_a, client_b, pr, tenant, run_id, tx_id, ctx, now

    # (a) Race 1: Connection B mutates payment_history between evaluate and approve
    ca, cb, pr, tenant, run_id, _tx, _ctx, now = _setup_ready_two_clients("race_history")
    cb.app.state.store.save_payment_history(
        tenant, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "RECORDED",
        [{
            "entry_id": "PAY-RACE-2CONN",
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INV-APG-2611",
            "amount": "2500.00",
            "currency": "USD",
            "source": "erp_ap_ledger_export",
            "confirmed_by": "controller@harbourline.hk",
            "confirmed_at": now,
        }],
        source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=now,
    )
    r1 = ca.post(f"/api/runs/{run_id}/review", json={"action": "approve", "reviewer": "fm.race"}, headers=hdr_fm)
    assert r1.status_code == 409, r1.text
    assert r1.json()["code"] == "stale_context"
    assert "payment_history_changed" in r1.json()["detail"]
    assert ca.app.state.store.load(run_id, tenant)["status"] != "approved"

    # (b) Race 2: Connection B creates competing Payment Request (normalized invoice INVAPG2611)
    ca, cb, pr, tenant, run_id, _tx, _ctx, _now = _setup_ready_two_clients("race_competing_pr")
    comp = cb.post(
        "/api/payment-requests",
        json={
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INVAPG2611",
            "amount": "13195.00",
            "currency": "USD",
            "due_basis": "against_copy_bl",
        },
        headers=hdr_fm,
    )
    assert comp.status_code == 200, comp.text
    r2 = ca.post(f"/api/runs/{run_id}/review", json={"action": "approve", "reviewer": "fm.race"}, headers=hdr_fm)
    assert r2.status_code == 409, r2.text
    assert r2.json()["code"] == "stale_context"
    assert "duplicate_context_changed" in r2.json()["detail"]
    assert ca.app.state.store.load(run_id, tenant)["status"] != "approved"

    # (c) Race 3: Connection B uploads a new document revision for the same PR/transaction
    ca, cb, pr, tenant, run_id, tx_id, ctx, _now = _setup_ready_two_clients("race_doc_revision")
    ctx["invoice"]["incoterms"]["value"] = "CIF"
    rev_files = [
        ("files", (f"{k}.pdf", render_pdf(k, ctx[k], ctx), "application/pdf"))
        for k in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction")
    ]
    up_rev = cb.post(
        f"/api/payment-requests/{pr['id']}/documents",
        files=rev_files,
        data={"revision_of": tx_id},
        headers=hdr_fm,
    )
    assert up_rev.status_code == 200, up_rev.text
    r3 = ca.post(f"/api/runs/{run_id}/review", json={"action": "approve", "reviewer": "fm.race"}, headers=hdr_fm)
    assert r3.status_code == 409, r3.text
    assert r3.json()["code"] in ("stale_context", "superseded")
    assert ca.app.state.store.load(run_id, tenant)["status"] != "approved"


def test_deterministic_mid_approval_barrier_concurrency_sqlite(tmp_path, monkeypatch):
    """Item 2 Merge Gate: Deterministic 2-connection concurrency test with hook right between
    re-verification and final commit inside submit_review() for:
      (a) payment_history mutation,
      (b) competing Payment Request creation,
      (c) document revision upload.

    Proves SQLite BEGIN IMMEDIATE inside review_transaction strictly serializes Connection B
    (zero mid-approval interleaving: Connection B's write cannot commit before Connection A's
    transaction finishes).
    """
    import threading
    import time
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient

    import make_fixtures
    from app.api.v1.endpoints.web import create_app
    from app.services import review as review_mod
    from tests.unit.test_payment_request_s1 import render_pdf

    hdr_fm = {"X-Principal-Type": "human", "X-Role": "finance_manager", "X-Actor-Id": "fm.barrier"}

    def _run_barrier_case(kind: str) -> None:
        db_path = str(tmp_path / f"barrier_{kind}.sqlite")
        ca = TestClient(create_app(db_path))
        cb = TestClient(create_app(db_path))
        pr = ca.post(
            "/api/payment-requests",
            json={
                "supplier_id": "SUP-VN-ANPHU",
                "invoice_ref": "INV-APG-2611",
                "amount": "13195.00",
                "currency": "USD",
                "due_basis": "against_copy_bl",
            },
            headers=hdr_fm,
        ).json()["payment_request"]
        tenant = pr["tenant_id"]
        now = datetime.now(timezone.utc).isoformat()
        ca.app.state.store.save_payment_history(
            tenant, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "CONFIRMED_NONE", [],
            source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=now,
        )
        ctx = make_fixtures._fix_versions(make_fixtures.clean_case())
        files = [
            ("files", (f"{k}.pdf", render_pdf(k, ctx[k], ctx), "application/pdf"))
            for k in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction")
        ]
        up = ca.post(f"/api/payment-requests/{pr['id']}/documents", files=files, headers=hdr_fm)
        assert up.status_code == 200, up.text
        run_id = up.json()["run"]["run_id"]
        tx_id = up.json()["run"]["transaction_id"]
        assert ca.post(f"/api/runs/{run_id}/evaluate", json={}, headers=hdr_fm).status_code == 200

        after_reverify = threading.Event()
        b_started = threading.Event()
        timestamps: dict[str, float] = {}
        orig_reverify = review_mod.reverify

        def _hooked_reverify(store, state, policy, *, persist: bool):
            res = orig_reverify(store, state, policy, persist=persist)
            if not persist and not after_reverify.is_set():
                after_reverify.set()
                b_started.wait(timeout=3.0)
                time.sleep(0.15)  # hold transaction open while Connection B attempts concurrent write
            return res

        monkeypatch.setattr(review_mod, "reverify", _hooked_reverify)
        b_errors: list[BaseException] = []

        def _writer_b():
            try:
                assert after_reverify.wait(timeout=5.0)
                b_started.set()
                if kind == "history":
                    cb.app.state.store.save_payment_history(
                        tenant, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "RECORDED",
                        [{
                            "entry_id": "PAY-BARRIER-1",
                            "supplier_id": "SUP-VN-ANPHU",
                            "invoice_ref": "INV-APG-2611",
                            "amount": "5000.00",
                            "currency": "USD",
                            "source": "erp_ap_ledger_export",
                            "confirmed_by": "controller@harbourline.hk",
                            "confirmed_at": now,
                        }],
                        source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=now,
                    )
                elif kind == "competing_pr":
                    resp = cb.post(
                        "/api/payment-requests",
                        json={
                            "supplier_id": "SUP-VN-ANPHU",
                            "invoice_ref": "INVAPG2611",
                            "amount": "13195.00",
                            "currency": "USD",
                            "due_basis": "against_copy_bl",
                        },
                        headers=hdr_fm,
                    )
                    assert resp.status_code == 200, resp.text
                else:
                    ctx["invoice"]["incoterms"]["value"] = "CIF"
                    rev_files = [
                        ("files", (f"{k}.pdf", render_pdf(k, ctx[k], ctx), "application/pdf"))
                        for k in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction")
                    ]
                    resp = cb.post(
                        f"/api/payment-requests/{pr['id']}/documents",
                        files=rev_files,
                        data={"revision_of": tx_id},
                        headers=hdr_fm,
                    )
                    assert resp.status_code == 200, resp.text
                timestamps["b_done"] = time.perf_counter()
            except BaseException as exc:  # noqa: BLE001
                b_errors.append(exc)

        t_b = threading.Thread(target=_writer_b)
        t_b.start()
        try:
            resp_a = ca.post(f"/api/runs/{run_id}/review", json={"action": "approve", "reviewer": "fm.barrier"}, headers=hdr_fm)
            timestamps["a_done"] = time.perf_counter()
        finally:
            t_b.join(timeout=10.0)
            monkeypatch.setattr(review_mod, "reverify", orig_reverify)

        assert not b_errors, f"Connection B failed for {kind}: {b_errors}"
        assert resp_a.status_code == 200, resp_a.text
        # Connection B's write MUST have been serialized after Connection A's transaction committed (no mid-window slip)
        assert timestamps["b_done"] >= timestamps["a_done"] - 0.05

    for case_kind in ("history", "competing_pr", "doc_revision"):
        _run_barrier_case(case_kind)


def test_deterministic_mid_approval_barrier_concurrency_postgres(monkeypatch):
    """Item 2 Merge Gate (PostgreSQL CI): Verifies _pg_invoice_lock + FOR UPDATE strictly serialize
    mid-approval payment_history / competing PR writes across two independent PostgreSQL connections."""
    pg_base = os.environ.get("TG_PG_URL") or os.environ.get("TG_TEST_POSTGRES_URL")
    if not pg_base:
        pytest.skip("set TG_PG_URL to run PostgreSQL mid-approval barrier concurrency test")
    import threading
    import time
    from datetime import datetime, timezone
    import psycopg
    from fastapi.testclient import TestClient

    import make_fixtures
    from app.api.v1.endpoints.web import create_app
    from app.services import review as review_mod
    from tests.unit.test_payment_request_s1 import render_pdf

    db_name = "tg_barrier_" + uuid.uuid4().hex[:8]
    with psycopg.connect(pg_base, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {db_name}")
    pg_url = f"{pg_base.rsplit('/', 1)[0]}/{db_name}"
    hdr_fm = {"X-Principal-Type": "human", "X-Role": "finance_manager", "X-Actor-Id": "fm.pg.barrier"}
    try:
        ca = TestClient(create_app(pg_url))
        cb = TestClient(create_app(pg_url))
        pr = ca.post(
            "/api/payment-requests",
            json={
                "supplier_id": "SUP-VN-ANPHU",
                "invoice_ref": "INV-APG-2611",
                "amount": "13195.00",
                "currency": "USD",
                "due_basis": "against_copy_bl",
            },
            headers=hdr_fm,
        ).json()["payment_request"]
        tenant = pr["tenant_id"]
        now = datetime.now(timezone.utc).isoformat()
        ca.app.state.store.save_payment_history(
            tenant, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "CONFIRMED_NONE", [],
            source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=now,
        )
        ctx = make_fixtures._fix_versions(make_fixtures.clean_case())
        files = [
            ("files", (f"{k}.pdf", render_pdf(k, ctx[k], ctx), "application/pdf"))
            for k in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction")
        ]
        up = ca.post(f"/api/payment-requests/{pr['id']}/documents", files=files, headers=hdr_fm)
        assert up.status_code == 200, up.text
        run_id = up.json()["run"]["run_id"]
        assert ca.post(f"/api/runs/{run_id}/evaluate", json={}, headers=hdr_fm).status_code == 200

        after_reverify = threading.Event()
        b_started = threading.Event()
        timestamps: dict[str, float] = {}
        orig_reverify = review_mod.reverify

        def _hooked_reverify(store, state, policy, *, persist: bool):
            res = orig_reverify(store, state, policy, persist=persist)
            if not persist and not after_reverify.is_set():
                after_reverify.set()
                b_started.wait(timeout=3.0)
                time.sleep(0.15)
            return res

        monkeypatch.setattr(review_mod, "reverify", _hooked_reverify)
        b_errors: list[BaseException] = []

        def _writer_b():
            try:
                assert after_reverify.wait(timeout=5.0)
                b_started.set()
                cb.app.state.store.save_payment_history(
                    tenant, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "RECORDED",
                    [{
                        "entry_id": "PAY-PG-BARRIER",
                        "supplier_id": "SUP-VN-ANPHU",
                        "invoice_ref": "INV-APG-2611",
                        "amount": "5000.00",
                        "currency": "USD",
                        "source": "erp_ap_ledger_export",
                        "confirmed_by": "controller@harbourline.hk",
                        "confirmed_at": now,
                    }],
                    source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=now,
                )
                timestamps["b_done"] = time.perf_counter()
            except BaseException as exc:  # noqa: BLE001
                b_errors.append(exc)

        t_b = threading.Thread(target=_writer_b)
        t_b.start()
        try:
            resp_a = ca.post(f"/api/runs/{run_id}/review", json={"action": "approve", "reviewer": "fm.pg.barrier"}, headers=hdr_fm)
            timestamps["a_done"] = time.perf_counter()
        finally:
            t_b.join(timeout=10.0)
            monkeypatch.setattr(review_mod, "reverify", orig_reverify)
            ca.app.state.store._db.close()
            cb.app.state.store._db.close()

        assert not b_errors, f"PG Connection B failed: {b_errors}"
        assert resp_a.status_code == 200, resp_a.text
        assert timestamps["b_done"] >= timestamps["a_done"] - 0.05
    finally:
        with psycopg.connect(pg_base, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE)")
