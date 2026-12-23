"""Regressions for the V2 flow as the UI drives it: public API only, nothing seeded behind the server's back."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.agents.providers.base import ModelTurn, ProviderError  # noqa: E402
from app.agents.providers.scripted import ScriptedProvider  # noqa: E402
from app.agents.providers.scripted import call as tool_call  # noqa: E402
from app.agents.runtime import service  # noqa: E402
from app.api.v1.endpoints.web import create_app  # noqa: E402
from app.domain.trust_boundary import strip_server_fields_for_client  # noqa: E402
from tests.smoke.test_safety_suite_s4_09 import _incoterms_differ, _v2_run  # noqa: E402

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"
TENANT = "t-harbourline"
AP, FM, CONTROLLER = ({"X-Role": r} for r in ("ap", "finance_manager", "controller"))
SOURCE = {"source": "ERP AP ledger export 23/12", "reviewer": "Hoa"}


@pytest.fixture
def cl(tmp_path):
    return TestClient(create_app(str(tmp_path / "v2.sqlite")))


def upload(cl, case, invoice, amount, extra=()):
    """What payment.js does: create the request, then post the files."""
    pr = cl.post("/api/payment-requests", json={
        "supplier_id": "SUP-VN-ANPHU", "invoice_ref": invoice, "amount": amount, "currency": "USD",
        "due_basis": "against_copy_bl"}).json()["payment_request"]
    files = [("files", (p.name, p.read_bytes(), "application/pdf")) for p in sorted((FIX / "pdf" / case).glob("*.pdf"))]
    files += [("files", (name, data, "message/rfc822")) for name, data in extra]
    return cl.post(f"/api/payment-requests/{pr['id']}/documents", files=files)


def clean_run(cl):
    r = upload(cl, "case1_clean", "INV-APG-2611", "13195.00")
    assert r.status_code == 200, r.text
    return r.json()["run"]["run_id"]


def evaluate(cl, rid, headers=AP):
    assert cl.post(f"/api/runs/{rid}/evaluate", json={"variant": "v2"}, headers=headers).status_code == 200
    return cl.get(f"/api/runs/{rid}/ledger", headers=headers).json()


def confirm_none(cl, rid, headers=CONTROLLER, **over):
    return cl.post(f"/api/runs/{rid}/payment-history/confirm-none", json={**SOURCE, **over}, headers=headers)


# ------------------------------------------------------------------ payment history

def test_clean_case_reaches_ready_and_approval_through_the_public_api_only(cl):
    rid = clean_run(cl)
    view = evaluate(cl, rid)
    assert (view["readiness"], view["payment_history_status"]) == ("BLOCKED", "UNKNOWN")

    r = confirm_none(cl, rid)
    assert r.status_code == 200, r.text
    assert r.json()["approval"]["can_approve"] is False  # confirming never skips re-verification

    view = evaluate(cl, rid, CONTROLLER)
    assert (view["readiness"], view["payment_history_status"]) == ("READY", "CONFIRMED_NONE")
    ok = cl.post(f"/api/runs/{rid}/review", json={"action": "approve", "reviewer": "Minh"}, headers=FM)
    assert ok.status_code == 200, ok.text
    rec = cl.app.state.store.get_payment_history_record(TENANT, "SUP-VN-ANPHU", "INV-APG-2611", "USD")
    assert (rec["confirmed_by"], rec["source"]) == ("hoa", SOURCE["source"])


def test_only_controller_confirms_history_and_attempts_are_audited(cl):
    rid = clean_run(cl)
    for headers in (AP, FM, {"X-Role": "cfo"}, {"X-Principal-Type": "agent"}, {}):
        assert confirm_none(cl, rid, headers).status_code == 403, headers
    assert confirm_none(cl, rid, source=" ").status_code == 400
    assert confirm_none(cl, rid, reviewer="").status_code == 400
    assert confirm_none(cl, "no-such-run").status_code == 404
    assert cl.app.state.store.get_payment_history_record(TENANT, "SUP-VN-ANPHU", "INV-APG-2611", "USD") is None
    assert confirm_none(cl, rid).status_code == 200
    events = [e["allowed"] for e in cl.get(f"/api/runs/{rid}/harness").json()["harness_audit"]
              if e["event_type"] == "payment_history_confirm"]
    assert events == [False] * 5 + [True]


def test_history_already_on_file_is_never_overwritten(cl):
    rid = clean_run(cl)
    store = cl.app.state.store
    paid = [{"entry_id": "P1", "supplier_id": "SUP-VN-ANPHU", "invoice_ref": "INV-APG-2611", "currency": "USD",
             "amount": "13195.00", "kind": "payment", "source": "erp", "confirmed_by": "ap",
             "confirmed_at": "2026-12-01T00:00:00+00:00"}]
    store.save_payment_history(TENANT, "SUP-VN-ANPHU", "INV-APG-2611", "USD", "RECORDED", paid, source="erp",
                               confirmed_by="ap", confirmed_at="2026-12-01T00:00:00+00:00")
    assert confirm_none(cl, rid).status_code == 409
    assert store.get_payment_history_record(TENANT, "SUP-VN-ANPHU", "INV-APG-2611", "USD")["status"] == "RECORDED"


# ------------------------------------------------------------------ emails

def eml(case):
    return [(p.name, p.read_bytes()) for p in sorted((FIX / "eml" / case).glob("*.eml"))]


def test_agent_finds_an_uploaded_email_and_proposes_the_price(cl, monkeypatch):
    r = upload(cl, "case2_mismatch", "INV-APG-2612", "13363.00", eml("case2_mismatch"))
    assert r.status_code == 200, r.text
    rid = r.json()["run"]["run_id"]
    seen = []

    def model(_system, messages, _tools):
        step = sum(m["role"] == "assistant" for m in messages)
        if step == 0:
            return ModelTurn(tool_calls=[tool_call("select_skill", skill_id="SKILL-008", reason="price differs")])
        if step == 1:
            return ModelTurn(tool_calls=[tool_call("search_emails", query="PL-220")])
        if step == 2:
            hits = json.loads(messages[-1]["content"][0]["content"])["emails"]
            seen.extend(hits)
            ref = "email:" + next(h["email_id"] for h in hits if h["from"].startswith("merch.lee"))
            return ModelTurn(tool_calls=[tool_call("propose_fact", field_name="unit_price", value="5.95",
                                                   subject="PL-220", source_ref=ref, rationale="buyer approved")])
        return ModelTurn(tool_calls=[tool_call("finish", outcome="needs_human", summary="confirm the price",
                                               evidence_refs=["RULE-008"])])

    from app.agents.providers.scripted import PolicyProvider
    monkeypatch.setattr(service.anthropic_provider, "available", lambda: True)
    monkeypatch.setattr(service.anthropic_provider, "AnthropicProvider", lambda: PolicyProvider(model))
    view = evaluate(cl, rid)
    assert len(seen) >= 2 and all("PO-HL-2026-119" in h["subject"] for h in seen)
    assert [(f["field"], f["value"]) for f in view["facts"]] == [("unit_price", "5.95")]
    assert view["readiness"] == "BLOCKED"  # an email never closes a finding


@pytest.mark.parametrize("files,code", [
    ([("note.eml", b"just some text, no headers")], 422),
    ([("big.eml", b"From: a@b.vn\nSubject: x\n\n" + b"x" * (2 * 1024 * 1024))], 413),
])
def test_unusable_email_is_refused_with_a_reason(cl, files, code):
    r = upload(cl, "case1_clean", "INV-APG-2611", "13195.00", files)
    assert r.status_code == code and files[0][0] in r.json()["detail"]


def test_emails_alone_are_not_a_document_set(cl):
    r = upload(cl, "no_such_folder", "INV-APG-2612", "13363.00", eml("case2_mismatch"))
    assert r.status_code == 422


# ------------------------------------------------------------------ approval without a role

def test_missing_role_header_cannot_skip_the_waiver(cl):
    p = strip_server_fields_for_client(json.loads((FIX / "case1_clean.json").read_text(encoding="utf-8")))
    p["bill_of_lading"]["is_draft"] = True
    rid = cl.post("/api/runs/json", json=p).json()["run_id"]
    approval = cl.get(f"/api/runs/{rid}").json()["approval"]
    assert (approval["can_approve"], approval["block_reason"]) == (False, "needs_waiver")
    body = {"action": "approve", "reviewer": "nobody", "note": "ok", "acknowledged": approval["requires_ack"]}
    for headers in ({}, FM):
        r = cl.post(f"/api/runs/{rid}/review", json=body, headers=headers)
        assert (r.status_code, r.json()["code"]) == (409, "needs_waiver"), headers
    assert cl.get(f"/api/runs/{rid}").json()["status"] == "awaiting_review"


def test_v2_run_is_never_approved_without_a_role(cl):
    rid, _ = _v2_run(cl)
    assert cl.get(f"/api/runs/{rid}/ledger").json()["readiness"] == "READY"
    assert cl.get(f"/api/runs/{rid}").json()["approval"]["can_approve"] is False
    r = cl.post(f"/api/runs/{rid}/review", json={"action": "approve", "reviewer": "nobody"})
    assert (r.status_code, r.json()["code"]) == (403, "role_required")


# ------------------------------------------------------------------ truthful status

def test_report_shows_v2_readiness_not_the_v1_decision(cl):
    rid = clean_run(cl)
    report = cl.get(f"/api/runs/{rid}/report").text
    assert "<b>Readiness:</b> NOT_ASSESSED" in report and "ready_for_approval" not in report


def test_live_agent_that_fails_is_reported_as_not_live(cl, monkeypatch):
    rid, _ = _v2_run(cl, _incoterms_differ)

    def broken(*_a):
        raise ProviderError("BadRequestError")

    provider = ScriptedProvider([])
    provider.complete = broken
    monkeypatch.setattr(service.anthropic_provider, "available", lambda: True)
    monkeypatch.setattr(service.anthropic_provider, "AnthropicProvider", lambda: provider)
    agent = evaluate(cl, rid)["agent"]
    assert (agent["provider_mode"], agent["stop_reason"], agent["fallback_used"]) == ("live", "SYSTEM_FAILURE", True)
