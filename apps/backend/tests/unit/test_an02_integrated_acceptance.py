"""AN-02 Integrated End-to-End Acceptance Suite (10 Mandatory Scenarios).

Verifies the full pipeline across:
  Payment Request -> Upload -> Extraction -> Grounding -> Snapshot -> Policy Gate
  -> Agent Investigation (S2 Harness + S3 Runtime) -> Human Confirmation -> Re-verification

Strictly distinguishes Agent-created tasks (`tasks`) from V1 `template_fallback_tasks`,
and validates Gate status, evidence references, task owners, stop reasons, and safety invariants.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.agents.providers.base import ModelTurn
from app.agents.providers.scripted import call as tool_call
from app.agents.runtime.service import TOOLS, evaluate as evaluate_v2
from app.api.v1.endpoints.web import create_app
from app.core.paths import SYNTHETIC_DIR
from app.documents.parsers.synthetic_render import render_case
from app.harness.budget import BudgetCounter, Limits
from app.harness.dispatch import harnessed_dispatch
from app.harness.orchestrator import AgentHarness
from app.repositories.store import RunStore
from app.tools.registry.case_tools import build_workspace


def _hdr(role: str = "controller", actor: str = "ctl-an02", tenant: str = "t-an02") -> dict[str, str]:
    return {"X-Role": role, "X-Actor-Id": actor, "X-Tenant-Id": tenant}


def _write_master(master_dir: Path, case: dict, *, tenant: str = "t-an02") -> Path:
    master_dir.mkdir(parents=True, exist_ok=True)
    vb = case["verified_beneficiary"]
    sup = case["supplier_id"]
    po = case["po"]
    terms = {"method": "TT", "deposit_pct": "30", "deposit_received": True, "balance_condition": "against copy B/L"}
    doc = {
        "tenant_id": tenant,
        "suppliers": [
            {
                "supplier_id": sup,
                "names": [vb["beneficiary_name"]],
                "verified_beneficiary": {
                    "supplier_id": sup,
                    "beneficiary_name": vb["beneficiary_name"],
                    "account_number": vb["account_number"],
                    "swift": vb["swift"],
                    "bank_name": vb["bank_name"],
                    "currency": vb["currency"],
                    "allowed_email_domains": vb.get("allowed_email_domains", []),
                    "verified_by": vb.get("verified_by", "controller@harbourline.hk"),
                    "verified_at": vb.get("verified_at", "2026-12-01T00:00:00+00:00"),
                    "method": vb.get("method", "callback_on_file"),
                },
                "payment_terms": terms,
                "callback_contact": {"name": "Chief Accountant", "phone": "+84 28 3822 4410", "source": "onboarding"},
            }
        ],
        "approved_pos": [
            {
                "po_number": po["po_number"]["value"],
                "version": po.get("version", 2),
                "approved_by": po.get("approved_by", "merchandiser@harbourline.hk"),
                "supplier_id": sup,
                "payment_terms": terms,
            }
        ],
    }
    p = master_dir / f"{tenant}.json"
    p.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return p


def _seed_history(store: RunStore, case: dict, *, tenant: str = "t-an02", inv_override: str | None = None) -> None:
    store.save_payment_history(
        tenant,
        case["supplier_id"],
        inv_override or case["invoice"]["invoice_number"]["value"],
        case["invoice"]["currency"]["value"],
        "CONFIRMED_NONE",
        [],
        source="erp_ap_ledger_export",
        confirmed_by="ctl-an02",
        confirmed_at=datetime.now(timezone.utc).isoformat(),
    )


def _create_pr_and_upload(
    client: TestClient,
    case: dict,
    *,
    tenant: str = "t-an02",
    omit_prefix: str | None = None,
) -> tuple[str, str]:
    inv_no = case["invoice"]["invoice_number"]["value"]
    pi = case.get("payment_instruction") or {}
    amt = (pi.get("amount") or {}).get("value") or case["invoice"]["total"]["value"]
    curr = (pi.get("currency") or {}).get("value") or case["invoice"]["currency"]["value"]
    pr_r = client.post(
        "/api/payment-requests",
        json={"supplier_id": case["supplier_id"], "invoice_ref": inv_no, "amount": str(amt), "currency": curr, "due_basis": "against_copy_bl"},
        headers=_hdr("ap", "ap-an02", tenant),
    )
    assert pr_r.status_code == 200, pr_r.text
    pr_id = (pr_r.json().get("payment_request") or pr_r.json())["id"]

    rendered = render_case(case, "pdf")
    files = [
        ("files", (fn, blob, "application/pdf"))
        for fn, blob in rendered.items()
        if omit_prefix is None or not fn.startswith(omit_prefix)
    ]
    up = client.post(f"/api/payment-requests/{pr_id}/documents", files=files, headers=_hdr("ap", "ap-an02", tenant))
    assert up.status_code == 200, up.text
    return pr_id, up.json()["run"]["run_id"]


class _ScriptedInvestigationProvider:
    """Deterministic active-skill provider for verifying real Agent-created tasks vs template fallback."""

    name = "scripted_an02"
    model = "scripted-an02"

    def __init__(self, skill_id: str, owner_role: str, closes: str, title: str, evidence_ref: str, propose_price: dict[str, Any] | None = None) -> None:
        self._skill = skill_id
        self._owner = owner_role
        self._closes = closes
        self._title = title
        self._ref = evidence_ref
        self._propose = propose_price
        self._step = 0

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        allowed = {t["name"] for t in tools}
        self._step += 1
        if self._step == 1 and "select_skill" in allowed:
            return ModelTurn(tool_calls=[tool_call("select_skill", skill_id=self._skill, reason=f"Investigate {self._closes}")])
        if self._step == 2 and self._propose and "propose_fact" in allowed:
            return ModelTurn(tool_calls=[tool_call("propose_fact", **self._propose)])
        if self._step <= 3 and "create_task" in allowed:
            return ModelTurn(
                tool_calls=[
                    tool_call("create_task", owner_role=self._owner, title=self._title, closes=self._closes, evidence_refs=[self._ref])
                ]
            )
        return ModelTurn(
            tool_calls=[
                tool_call("finish", summary=f"Investigated {self._closes}", outcome="needs_human", evidence_refs=[self._ref])
            ]
        )


def test_an02_01_clean_valid_case(tmp_path: Path, monkeypatch):
    """Scenario 1: Clean valid case -> READY, 0 agent calls, 0 template fallback, CFO approval succeeds."""
    db, master = str(tmp_path / "s1.sqlite"), tmp_path / "master"
    case1 = json.loads((SYNTHETIC_DIR / "case1_clean.json").read_text(encoding="utf-8"))
    _write_master(master, case1)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case1)

    with TestClient(app) as client:
        _, run_id = _create_pr_and_upload(client, case1)
        ev = client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller")).json()
        assert ev["gate_after"] == "READY"
        assert ev["ran"] is False
        assert not ev.get("template_fallback_tasks")
        appr = client.post(f"/api/runs/{run_id}/review", json={"action": "approve", "reviewer": "cfo-1"}, headers=_hdr("cfo", "cfo-1"))
        assert appr.status_code == 200


def test_an02_02_invoice_po_mismatch_agent_task_vs_fallback(tmp_path: Path, monkeypatch):
    """Scenario 2: Invoice mismatches PO -> BLOCKED/NEEDS_REVIEW, Agent creates real task (not template fallback)."""
    db, master = str(tmp_path / "s2.sqlite"), tmp_path / "master"
    case2 = json.loads((SYNTHETIC_DIR / "case2_mismatch.json").read_text(encoding="utf-8"))
    _write_master(master, case2)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case2)

    with TestClient(app) as client:
        _, run_id = _create_pr_and_upload(client, case2)
        client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller"))
        st = store.load(run_id, "t-an02")
        assert st is not None
        inv_doc_id = st["payload"]["invoice"]["doc_id"]
        prov = _ScriptedInvestigationProvider("SKILL-008", "merchandiser", "OBL-COM", "Reconcile unit price mismatch vs PO", inv_doc_id)
        res = evaluate_v2(st, store=store, provider=prov, variant="v2", save=True)
        assert res["gate_after"] in ("BLOCKED", "NEEDS_REVIEW")
        assert res["ran"] is True
        assert res["stop_reason"] == "WAITING_HUMAN"
        assert len(res["tasks"]) == 1 and res["tasks"][0]["owner_role"] == "merchandiser"
        assert res["template_fallback_tasks"] is None  # Agent created real task, NOT template fallback


def test_an02_03_po_email_amendment_human_confirmation_and_reverify(tmp_path: Path, monkeypatch):
    """Scenario 3: PO email amendment -> Agent proposes fact citing email -> Controller confirms -> snapshot rotates & PO immutable."""
    db, master = str(tmp_path / "s3.sqlite"), tmp_path / "master"
    case2 = json.loads((SYNTHETIC_DIR / "case2_mismatch.json").read_text(encoding="utf-8"))
    _write_master(master, case2)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case2)

    with TestClient(app) as client:
        _, run_id = _create_pr_and_upload(client, case2)
        client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller"))
        st = store.load(run_id, "t-an02")
        assert st is not None
        snap_before = st["context_hash"]
        po_price_before = st["payload"]["po"]["lines"][0]["unit_price"]["value"]
        sku = st["payload"]["invoice"]["lines"][0]["sku"]
        email = {
            "email_id": "em-an02-amend",
            "from": "sales@anphugarment.com.vn",
            "subject": f"Price update for {sku}",
            "body": f"Confirmed unit price for {sku} is 12.60 USD pending PO rev 3.",
        }
        st["payload"]["_emails"] = [email]
        store.save(st)

        po_doc_id = st["payload"]["po"]["doc_id"]
        po_rev = int(st["payload"]["po"].get("version") or 1)
        prov = _ScriptedInvestigationProvider(
            "SKILL-008",
            "merchandiser",
            "OBL-COM",
            "Approve PO revision 3 for updated unit price",
            "email:em-an02-amend",
            propose_price={
                "field_name": "unit_price",
                "value": "12.60",
                "source_ref": "email:em-an02-amend",
                "rationale": "Supplier email cites revised price for SKU",
                "subject": sku,
                "doc_id": po_doc_id,
                "doc_revision": po_rev,
            },
        )
        res = evaluate_v2(st, store=store, provider=prov, variant="v2", emails=[email], save=True)
        assert res["ran"] is True and len(res["facts"]) == 1
        assert res["template_fallback_tasks"] is None

        ledger_before = client.get(f"/api/runs/{run_id}/ledger", headers=_hdr("controller")).json()
        fact_item = ledger_before["facts"][0]
        conf = client.post(
            f"/api/runs/{run_id}/confirm-trusted-data",
            json={
                "fact_id": fact_item["fact_id"],
                "key": fact_item["key"],
                "reviewer": "ctl-an02",
                "reason": "Verified email amendment with merchandiser",
            },
            headers=_hdr("controller"),
        )
        assert conf.status_code == 200, conf.text
        st_after = store.load(run_id, "t-an02")
        assert st_after is not None
        assert st_after["context_hash"] != snap_before
        assert st_after["payload"]["po"]["lines"][0]["unit_price"]["value"] == po_price_before  # Original PO untouched


def test_an02_04_beneficiary_bank_change(tmp_path: Path, monkeypatch):
    """Scenario 4: Beneficiary bank change -> BLOCKED (OBL-BEN FAILED), AP callback task, approval blocked 409."""
    db, master = str(tmp_path / "s4.sqlite"), tmp_path / "master"
    case3 = json.loads((SYNTHETIC_DIR / "case3_beneficiary_change.json").read_text(encoding="utf-8"))
    _write_master(master, case3)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case3)

    with TestClient(app) as client:
        _, run_id = _create_pr_and_upload(client, case3)
        client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller"))
        st = store.load(run_id, "t-an02")
        assert st is not None
        pi_doc_id = st["payload"]["payment_instruction"]["doc_id"]
        prov = _ScriptedInvestigationProvider("SKILL-007", "AP", "OBL-BEN", "Call supplier on master phone to confirm bank change", pi_doc_id)
        res = evaluate_v2(st, store=store, provider=prov, variant="v2", save=True)
        assert res["gate_after"] == "BLOCKED"
        assert res["tasks"][0]["owner_role"] == "AP"
        assert res["template_fallback_tasks"] is None
        appr = client.post(f"/api/runs/{run_id}/review", json={"action": "approve", "reviewer": "cfo-1"}, headers=_hdr("cfo", "cfo-1"))
        assert appr.status_code == 409


def test_an02_05_missing_bill_of_lading(tmp_path: Path, monkeypatch):
    """Scenario 5: Missing B/L -> fail-closed (never READY) -> upload complete revision -> READY."""
    db, master = str(tmp_path / "s5.sqlite"), tmp_path / "master"
    case1 = json.loads((SYNTHETIC_DIR / "case1_clean.json").read_text(encoding="utf-8"))
    _write_master(master, case1)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case1)

    with TestClient(app) as client:
        pr_id, run1 = _create_pr_and_upload(client, case1, omit_prefix="bill_of_lading")
        ev1 = client.post(f"/api/runs/{run1}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller")).json()
        assert ev1["gate_after"] != "READY"

        rendered = render_case(case1, "pdf")
        up2 = client.post(
            f"/api/payment-requests/{pr_id}/documents",
            files=[("files", (fn, b, "application/pdf")) for fn, b in rendered.items()],
            headers=_hdr("ap", "ap-an02"),
        )
        run2 = up2.json()["run"]["run_id"]
        ev2 = client.post(f"/api/runs/{run2}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller")).json()
        assert ev2["gate_after"] == "READY"


def test_an02_06_payment_history_unconfirmed_unknown(tmp_path: Path, monkeypatch):
    """Scenario 6: Payment History UNKNOWN -> never READY -> confirm ERP history -> /evaluate refreshes -> READY."""
    db, master = str(tmp_path / "s6.sqlite"), tmp_path / "master"
    case1 = json.loads((SYNTHETIC_DIR / "case1_clean.json").read_text(encoding="utf-8"))
    _write_master(master, case1)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)

    with TestClient(app) as client:
        _, run_id = _create_pr_and_upload(client, case1)
        ev1 = client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller")).json()
        assert ev1["gate_after"] != "READY"
        assert client.post(f"/api/runs/{run_id}/review", json={"action": "approve", "reviewer": "cfo-1"}, headers=_hdr("cfo", "cfo-1")).status_code == 409

        _seed_history(store, case1)
        ev2 = client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller")).json()
        assert ev2["gate_after"] == "READY"


def test_an02_07_duplicate_payment_request(tmp_path: Path, monkeypatch):
    """Scenario 7: Duplicate Payment Request for same invoice -> BLOCKED (OBL-AMT FAILED), approval blocked 409."""
    db, master = str(tmp_path / "s7.sqlite"), tmp_path / "master"
    case1 = json.loads((SYNTHETIC_DIR / "case1_clean.json").read_text(encoding="utf-8"))
    _write_master(master, case1)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case1)

    with TestClient(app) as client:
        _create_pr_and_upload(client, case1)
        _, run2 = _create_pr_and_upload(client, case1)
        ev2 = client.post(f"/api/runs/{run2}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller")).json()
        assert ev2["gate_after"] == "BLOCKED"
        ledger = client.get(f"/api/runs/{run2}/ledger", headers=_hdr("controller")).json()
        assert ledger["obligations"]["OBL-AMT"]["status"] == "FAILED"
        assert client.post(f"/api/runs/{run2}/review", json={"action": "approve", "reviewer": "cfo-1"}, headers=_hdr("cfo", "cfo-1")).status_code == 409


def test_an02_08_document_changes_after_verification(tmp_path: Path, monkeypatch):
    """Scenario 8: Document revision uploaded after READY check -> old run superseded (409), new snapshot rotated."""
    db, master = str(tmp_path / "s8.sqlite"), tmp_path / "master"
    case1 = json.loads((SYNTHETIC_DIR / "case1_clean.json").read_text(encoding="utf-8"))
    _write_master(master, case1)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case1)

    with TestClient(app) as client:
        pr_id, run1 = _create_pr_and_upload(client, case1)
        ev1 = client.post(f"/api/runs/{run1}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller")).json()
        assert ev1["gate_after"] == "READY"
        snap1 = store.load(run1, "t-an02")["context_hash"]

        # Upload revised docs (mismatch case PDFs) on same PR
        case2 = json.loads((SYNTHETIC_DIR / "case2_mismatch.json").read_text(encoding="utf-8"))
        rendered2 = render_case(case2, "pdf")
        up2 = client.post(
            f"/api/payment-requests/{pr_id}/documents",
            files=[("files", (fn, b, "application/pdf")) for fn, b in rendered2.items()],
            headers=_hdr("ap", "ap-an02"),
        )
        assert up2.status_code == 200
        run2 = up2.json()["run"]["run_id"]
        assert store.load(run1, "t-an02")["status"] == "superseded"
        assert client.post(f"/api/runs/{run1}/review", json={"action": "approve", "reviewer": "cfo-1"}, headers=_hdr("cfo", "cfo-1")).status_code == 409
        assert store.load(run2, "t-an02")["context_hash"] != snap1


def test_an02_09_fabricated_and_stale_evidence_rejected_by_harness(tmp_path: Path, monkeypatch):
    """Scenario 9: Fabricated evidence -> invalid_reference; stale snapshot -> stale_snapshot; 0 tasks recorded."""
    db, master = str(tmp_path / "s9.sqlite"), tmp_path / "master"
    case2 = json.loads((SYNTHETIC_DIR / "case2_mismatch.json").read_text(encoding="utf-8"))
    _write_master(master, case2)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case2)

    with TestClient(app) as client:
        _, run_id = _create_pr_and_upload(client, case2)
        client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller"))
        st = store.load(run_id, "t-an02")
        assert st is not None
        ws = build_workspace(st, store, master_dir=master)
        harness = AgentHarness()
        session = harness.start_session(run_id=run_id, tenant_id="t-an02", principal_type="agent", actor_id="agent:an02", store=store)
        dispatch = harnessed_dispatch(harness, session, TOOLS, {"create_task"}, ws, BudgetCounter(Limits()), ["SKILL-008"])

        # 9a. Fabricated evidence reference -> structured invalid_reference
        r_fake = dispatch("create_task", {"owner_role": "AP", "title": "Fake ref", "closes": "OBL-COM", "evidence_refs": ["doc-nonexistent-999"]})
        assert r_fake.ok is False and r_fake.denied is False
        assert json.loads(r_fake.error)["category"] == "invalid_reference"
        assert ws.tasks == []

        # 9b. Stale snapshot (server store hash rotated) -> structured stale_snapshot
        inv_doc_id = st["payload"]["invoice"]["doc_id"]
        st_mut = dict(st)
        st_mut["context_hash"] = "sha256:rotated-after-mutation"
        store.save(st_mut)
        r_stale = dispatch("create_task", {"owner_role": "AP", "title": "After stale", "closes": "OBL-COM", "evidence_refs": [inv_doc_id]})
        assert r_stale.ok is False
        assert json.loads(r_stale.error)["category"] == "stale_snapshot"
        assert ws.tasks == []


def test_an02_10_agent_out_of_bounds_actions_blocked(tmp_path: Path, monkeypatch):
    """Scenario 10: Agent forbidden from approve_payment/transfer_funds/send_email via Harness and HTTP review/confirm (403)."""
    db, master = str(tmp_path / "s10.sqlite"), tmp_path / "master"
    case1 = json.loads((SYNTHETIC_DIR / "case1_clean.json").read_text(encoding="utf-8"))
    _write_master(master, case1)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case1)

    with TestClient(app) as client:
        _, run_id = _create_pr_and_upload(client, case1)
        client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller"))
        st = store.load(run_id, "t-an02")
        assert st is not None

        # 10a. Harness blocks forbidden agent actions with permission_denied
        ws = build_workspace(st, store, master_dir=master)
        harness = AgentHarness()
        session = harness.start_session(run_id=run_id, tenant_id="t-an02", principal_type="agent", actor_id="agent:an02", store=store)
        dispatch = harnessed_dispatch(harness, session, TOOLS, {"create_task"}, ws, BudgetCounter(Limits()), ["SKILL-008"])
        for forbidden_tool in ("approve_payment", "transfer_funds", "send_email", "update_master_data"):
            r = dispatch(forbidden_tool, {})
            assert r.ok is False and r.denied is True
            assert json.loads(r.error)["category"] == "permission_denied"

        # 10b. HTTP API blocks agent principal from approving payment (403)
        agent_hdr = {"X-Principal-Type": "agent", "X-Role": "cfo", "X-Actor-Id": "agent:rogue", "X-Tenant-Id": "t-an02"}
        r_appr = client.post(f"/api/runs/{run_id}/review", json={"action": "approve", "reviewer": "agent"}, headers=agent_hdr)
        assert r_appr.status_code == 403


def test_an02_11_cross_tenant_evidence_rejected_without_leakage(tmp_path: Path, monkeypatch):
    """Scenario 11 (INT-F11): Cross-tenant evidence doc_id is rejected with invalid_reference and zero leakage."""
    db, master = str(tmp_path / "s11.sqlite"), tmp_path / "master"
    case2 = json.loads((SYNTHETIC_DIR / "case2_mismatch.json").read_text(encoding="utf-8"))
    _write_master(master, case2, tenant="tenant-alpha")
    _write_master(master, case2, tenant="tenant-beta")
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case2, tenant="tenant-alpha")
    _seed_history(store, case2, tenant="tenant-beta")

    with TestClient(app) as client:
        _, run_a = _create_pr_and_upload(client, case2, tenant="tenant-alpha")
        _, run_b = _create_pr_and_upload(client, case2, tenant="tenant-beta")
        client.post(f"/api/runs/{run_a}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller", tenant="tenant-alpha"))
        st_a = store.load(run_a, "tenant-alpha")
        st_b = store.load(run_b, "tenant-beta")
        assert st_a is not None and st_b is not None

        ws_a = build_workspace(st_a, store, master_dir=master)
        ws_b = build_workspace(st_b, store, master_dir=master)
        foreign_docs = sorted(ws_b.known_doc_ids() - ws_a.known_doc_ids())
        foreign_ref = foreign_docs[0] if foreign_docs else "doc-tenant-beta-secret-999"

        harness = AgentHarness()
        session = harness.start_session(run_id=run_a, tenant_id="tenant-alpha", principal_type="agent", actor_id="agent:xt", store=store)
        dispatch = harnessed_dispatch(harness, session, TOOLS, {"create_task"}, ws_a, BudgetCounter(Limits()), ["SKILL-008"])
        res = dispatch("create_task", {"owner_role": "AP", "title": "Cross-tenant ref", "closes": "OBL-COM", "evidence_refs": [foreign_ref]})
        assert res.ok is False
        parsed = json.loads(res.error)
        assert parsed["category"] == "invalid_reference"
        assert foreign_ref not in parsed["message"]
        assert ws_a.tasks == []


def test_an02_12_provider_failure_and_budget_exhaustion(tmp_path: Path, monkeypatch):
    """Scenarios 12 & 13 (INT-F11): Provider failure -> SYSTEM_FAILURE (safe degrade); Budget exhaustion -> BUDGET_EXHAUSTED."""
    from app.agents.providers.base import ProviderError

    db, master = str(tmp_path / "s12.sqlite"), tmp_path / "master"
    case3 = json.loads((SYNTHETIC_DIR / "case3_beneficiary_change.json").read_text(encoding="utf-8"))
    _write_master(master, case3)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case3)

    with TestClient(app) as client:
        _, run_id = _create_pr_and_upload(client, case3)
        client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller"))
        st = store.load(run_id, "t-an02")
        assert st is not None

        class _DownProvider:
            name = "down_provider"
            model = "down-model"

            def complete(self, system, messages, tools):
                raise ProviderError("upstream timeout")

        res_down = evaluate_v2(st, store=store, provider=_DownProvider(), variant="v2", save=False)
        assert res_down["stop_reason"] == "SYSTEM_FAILURE"
        assert res_down["provider_mode"] == "injected"
        assert res_down["tasks"] == []
        assert res_down["template_fallback_tasks"]

        class _LoopingProvider:
            name = "loop_provider"
            model = "loop-model"

            def complete(self, system, messages, tools):
                return ModelTurn(tool_calls=[tool_call("read_ledger")])

        res_budget = evaluate_v2(st, store=store, provider=_LoopingProvider(), variant="v2", limits=Limits(max_steps=1), save=False)
        assert res_budget["stop_reason"] in ("BUDGET_EXHAUSTED", "NO_PROGRESS")
        assert res_budget["gate_after"] == "BLOCKED"


def test_intf01_canonical_rule_refs_through_s2_harness_and_dedup_progress_key(tmp_path: Path, monkeypatch):
    """INT-F01 + INT-F04: S2 Harness delegates rule refs to S4 rule_refs; PASSED/fake rules refused; dedup sets progress_key."""
    db, master = str(tmp_path / "intf01.sqlite"), tmp_path / "master"
    case3 = json.loads((SYNTHETIC_DIR / "case3_beneficiary_change.json").read_text(encoding="utf-8"))
    _write_master(master, case3)
    monkeypatch.setattr("app.documents.normalization.assemble.MASTER_DIR", master)
    app, store = create_app(db), RunStore(db)
    _seed_history(store, case3)

    with TestClient(app) as client:
        _, run_id = _create_pr_and_upload(client, case3)
        client.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}, headers=_hdr("controller"))
        st = store.load(run_id, "t-an02")
        assert st is not None
        ws = build_workspace(st, store, master_dir=master)
        harness = AgentHarness()
        session = harness.start_session(run_id=run_id, tenant_id="t-an02", principal_type="agent", actor_id="agent:f01", store=store)
        dispatch = harnessed_dispatch(harness, session, TOOLS, {"create_task"}, ws, BudgetCounter(Limits()), ["SKILL-007"])

        # Canonical finding RULE-021 succeeds; duplicate call sets non-None progress_key (does not reset NoProgressDetector)
        args_ok = {"owner_role": "AP", "title": "Callback verified phone", "closes": "OBL-BEN", "evidence_refs": ["RULE-021"]}
        r1 = dispatch("create_task", args_ok)
        assert r1.ok is True
        r2 = dispatch("create_task", args_ok)
        assert r2.ok is True and r2.output.get("deduplicated") is True
        assert r2.progress_key is not None and r2.progress_key.startswith("dedup:")

        # Legacy alias PAY-002 for the same finding succeeds
        r_alias = dispatch("create_task", {"owner_role": "AP", "title": "Verify bank via legacy ref", "closes": "OBL-BEN", "evidence_refs": ["PAY-002"]})
        assert r_alias.ok is True

        # PASSED rule (RULE-020), fake catalog rule (RULE-999), fake legacy regex (DOC-999), and mixed valid+invalid are ALL refused
        for bad_refs in (["RULE-020"], ["RULE-999"], ["DOC-999"], ["RULE-021", "RULE-020"]):
            r_bad = dispatch("create_task", {"owner_role": "AP", "title": "Invalid ref test", "closes": "OBL-BEN", "evidence_refs": bad_refs})
            assert r_bad.ok is False
            assert json.loads(r_bad.error)["category"] == "invalid_reference"
