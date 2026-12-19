"""S1-06 Unit & Integration Tests: PO Reconstruction (SKILL-003) & Case 2 Agent Flow."""

from __future__ import annotations

import json
from pathlib import Path

import make_fixtures
from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.providers.base import ModelTurn
from app.agents.providers.scripted import PolicyProvider, call
from app.agents.runtime.service import TOOLS, evaluate
from app.documents.extraction.extract import extract
from app.documents.normalization.assemble import assemble, load_master
from app.documents.parsers.synthetic_render import render_pdf
from app.repositories.store import RunStore
from app.schemas.v2_contracts import SkillStatus
from app.skills.po_reconstruction.reconstruct import reconstruct_po_timeline
from app.skills.registry.loader import active_skills, load_skills
from app.tools.registry.case_tools import CaseWorkspace

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


def test_assemble_retains_full_po_version_history():
    ctx_v1 = make_fixtures._fix_versions(make_fixtures.clean_case())
    ctx_v2 = make_fixtures._fix_versions(make_fixtures.clean_case())
    ctx_v2["po"]["lines"][1]["unit_price"]["value"] = "5.95"
    ctx_v2["po"]["lines"][1]["amount"]["value"] = "7140.00"
    ctx_v2["po"]["total"]["value"] = "13540.00"

    ex1 = extract(render_pdf("po", ctx_v1["po"], ctx_v1), "po_v1.pdf")
    ex2 = extract(render_pdf("po", ctx_v2["po"], ctx_v2), "po_v2.pdf")
    master = load_master("t-harbourline")

    _, reg1, _ = assemble([ex1], "t-harbourline", master)
    _, reg2, _ = assemble([ex2], "t-harbourline", master, previous=reg1)

    po_entry = next(v for v in reg2.values() if v["doc_type"] == "PO")
    assert len(po_entry["versions"]) == 2
    assert len(po_entry["version_history"]) == 2
    assert po_entry["version_history"][0]["version"] == 1
    assert po_entry["version_history"][1]["version"] == 2
    assert po_entry["version_history"][0]["lines"] != po_entry["version_history"][1]["lines"]

    recon, skill_res = reconstruct_po_timeline(
        po_doc=ctx_v2["po"],
        invoice_doc=None,
        po_register=reg2,
        master_approved_pos=master.get("approved_pos", []),
        emails=[],
    )
    assert len(recon["timeline"]) == 2
    assert any(d["sku"] == "PL-220" and d["unit_price_changed"] for d in recon["line_item_diffs"])
    assert recon["approval_status"] == "unapproved_pending_human"
    assert skill_res.skill_id == "SKILL-003" and skill_res.status == SkillStatus.NEEDS_HUMAN


def test_po_reconstruction_case2_email_evidence_and_unapproved_proposed_fact():
    case2 = json.loads((FIX / "case2_mismatch.json").read_text(encoding="utf-8"))
    emails = json.loads((FIX / "emails" / "TX-2026-0002.json").read_text(encoding="utf-8"))["emails"]
    master = load_master("t-harbourline")

    recon, skill_res = reconstruct_po_timeline(
        po_doc=case2["po"],
        invoice_doc=case2["invoice"],
        po_register={},
        master_approved_pos=master.get("approved_pos", []),
        emails=emails,
    )
    assert recon["approval_status"] == "unapproved_pending_human"
    assert any(d["sku"] == "PL-220" and d["old_unit_price"] == "5.75" and d["new_unit_price"] == "5.95"
               for d in recon["line_item_diffs"])
    assert len(recon["related_email_evidence"]) >= 2
    assert any(
        pf["field_name"] == "unit_price"
        and pf["sku"] == "PL-220"
        and pf["proposed_value"] == "5.95"
        and pf["status"] == "unapproved_pending_human"
        for pf in recon["proposed_facts"]
    )
    assert skill_res.status == SkillStatus.NEEDS_HUMAN


def test_skill003_registered_and_agent_investigates_case2_without_setting_ready():
    skills = load_skills()
    s3 = skills["SKILL-003"]
    assert s3.active is True and s3.mode == "investigate"
    assert set(s3.tools) <= TOOLS.names()
    assert "SKILL-003" in [s.skill_id for s in active_skills(["OBL-COM"])]

    store = RunStore()
    eng = Engine(store=store, registry=default_registry(backoff_s=0))
    st = eng.run(json.loads((FIX / "case2_mismatch.json").read_text(encoding="utf-8")))

    # Execute compare_po_revisions via ToolRegistry directly
    ws = CaseWorkspace(
        state=st,
        master=load_master("t-harbourline"),
        emails=json.loads((FIX / "emails" / "TX-2026-0002.json").read_text(encoding="utf-8"))["emails"],
    )
    tr = TOOLS.execute("compare_po_revisions", {}, set(s3.tools), ws)
    assert tr.ok is True
    assert tr.output["approval_status"] == "unapproved_pending_human"
    assert any(pf["proposed_value"] == "5.95" for pf in tr.output["proposed_facts"])

    # Full Agent Loop on Case 2 using SKILL-003 tools -> never sets READY
    def case2_model(system, messages, tools):
        called = [b["name"] for m in messages if m["role"] == "assistant" for b in m["content"] if b.get("type") == "tool_use"]
        if "select_skill" not in called:  # INT-03: skill tools become visible only after activation
            return ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-003", reason="OBL-COM price mismatch")])
        if "compare_po_revisions" not in called:
            return ModelTurn(tool_calls=[call("compare_po_revisions"), call("search_emails", query="PL-220 5.95")], tokens_in=500)
        if "propose_fact" not in called:
            return ModelTurn(
                tool_calls=[
                    call("propose_fact", field_name="unit_price", value="5.95", source_ref="email:e2-2",
                         rationale="Merchandiser agreed USD 5.95 for PL-220 in email:e2-2; awaiting PO register update"),
                    call("create_task", owner_role="merchandiser", closes="OBL-COM",
                         title="Issue approved PO revision for PL-220 at 5.95", evidence_refs=["DOC-023", "email:e2-2"]),
                    call("draft_request", recipient="merchandiser", subject="Confirm PO-HL-2026-118 revision",
                         body="Please issue approved PO revision for PL-220 at USD 5.95.", evidence_refs=["email:e2-2"]),
                ],
                tokens_in=600,
            )
        return ModelTurn(
            tool_calls=[call("finish", summary="Found email agreement for PL-220 5.95; awaiting human PO register update.",
                             outcome="waiting_external", evidence_refs=["DOC-023", "email:e2-2"])],
            tokens_in=400,
        )

    res = evaluate(st, store, provider=PolicyProvider(case2_model))
    assert "SKILL-003" in res["skills"]
    assert res["gate_after"] == "BLOCKED"  # Agent NEVER produces READY
    assert res["facts"][0]["value"] == "5.95" and res["facts"][0]["status"] == "pending_human_confirmation"
    assert res["drafts"][0]["auto_send"] is False


# --------------------------------------------------------------------------- #
# PO Revision Integrity Negative Tests (document_version vs po_revision)
# --------------------------------------------------------------------------- #
def test_first_upload_with_po_revision_3_uses_business_revision_not_upload_count():
    ctx_rev3 = make_fixtures._fix_versions(make_fixtures.clean_case())
    ctx_rev3["po"]["version"] = 3  # First upload (document_version=1), business revision=3
    ex = extract(render_pdf("po", ctx_rev3["po"], ctx_rev3), "po_rev3.pdf")
    master = load_master("t-harbourline")  # master only approves rev 2

    ctx_out, reg, _ = assemble([ex], "t-harbourline", master)
    assert ctx_out["po"]["document_version"] == 1
    assert ctx_out["po"]["po_revision"] == 3
    assert ctx_out["po"]["approved"] is False  # rev 3 is NOT in approval register

    recon, _ = reconstruct_po_timeline(
        po_doc=ctx_out["po"], po_register=reg, master_approved_pos=master["approved_pos"], emails=[]
    )
    assert recon["timeline"][0]["document_version"] == 1
    assert recon["timeline"][0]["po_revision"] == 3
    assert recon["approval_status"] == "unapproved_pending_human"


def test_missing_po_revision_never_approved_even_on_second_upload():
    import io
    from reportlab.pdfgen import canvas

    def _po_no_rev(total: str) -> bytes:
        buf = io.BytesIO()
        c = canvas.Canvas(buf)
        c.setFont("Helvetica", 10)
        for i, line in enumerate([
            "PURCHASE ORDER",
            "PO Number: PO-HL-2026-118",
            "Currency: USD",
            f"Total: {total}",
        ]):
            c.drawString(40, 760 - 16 * i, line)
        c.save()
        return buf.getvalue()

    master = load_master("t-harbourline")  # has PO-HL-2026-118 rev 2
    ex1 = extract(_po_no_rev("18850.00"), "po_no_rev_1.pdf")
    ex2 = extract(_po_no_rev("18851.00"), "po_no_rev_2.pdf")
    _, reg1, _ = assemble([ex1], "t-harbourline", master)
    ctx2, reg2, _ = assemble([ex2], "t-harbourline", master, previous=reg1)

    # Even though this is upload #2 (document_version=2), po_revision is None -> MUST NOT be approved!
    assert ctx2["po"]["document_version"] == 2
    assert ctx2["po"]["po_revision"] is None
    assert ctx2["po"]["approved"] is False

    recon, _ = reconstruct_po_timeline(
        po_doc=ctx2["po"], po_register=reg2, master_approved_pos=master["approved_pos"], emails=[]
    )
    assert "missing_po_revision" in recon["integrity_warnings"]
    assert recon["approval_status"] == "unapproved_pending_human"


def test_reupload_older_revision_flagged_unapproved():
    ctx_r3 = make_fixtures._fix_versions(make_fixtures.clean_case())
    ctx_r3["po"]["version"] = 3
    ctx_r1 = make_fixtures._fix_versions(make_fixtures.clean_case())
    ctx_r1["po"]["version"] = 1

    master = load_master("t-harbourline")
    ex_r3 = extract(render_pdf("po", ctx_r3["po"], ctx_r3), "po_r3.pdf")
    ex_r1 = extract(render_pdf("po", ctx_r1["po"], ctx_r1), "po_r1.pdf")
    _, reg1, _ = assemble([ex_r3], "t-harbourline", master)
    ctx2, reg2, _ = assemble([ex_r1], "t-harbourline", master, previous=reg1)

    recon, _ = reconstruct_po_timeline(
        po_doc=ctx2["po"], po_register=reg2, master_approved_pos=master["approved_pos"], emails=[]
    )
    assert any(w.startswith("older_revision_reuploaded:") for w in recon["integrity_warnings"])
    assert recon["approval_status"] == "unapproved_pending_human"


def test_same_po_revision_with_modified_content_flagged_tampered():
    ctx_a = make_fixtures._fix_versions(make_fixtures.clean_case())
    ctx_a["po"]["version"] = 2
    ctx_b = make_fixtures._fix_versions(make_fixtures.clean_case())
    ctx_b["po"]["version"] = 2  # SAME business revision 2, DIFFERENT price/total!
    ctx_b["po"]["lines"][1]["unit_price"]["value"] = "5.95"
    ctx_b["po"]["lines"][1]["amount"]["value"] = "7140.00"
    ctx_b["po"]["total"]["value"] = "19090.00"

    master = load_master("t-harbourline")
    ex_a = extract(render_pdf("po", ctx_a["po"], ctx_a), "po_v2_orig.pdf")
    ex_b = extract(render_pdf("po", ctx_b["po"], ctx_b), "po_v2_tampered.pdf")
    _, reg1, _ = assemble([ex_a], "t-harbourline", master)
    ctx2, reg2, _ = assemble([ex_b], "t-harbourline", master, previous=reg1)

    recon, _ = reconstruct_po_timeline(
        po_doc=ctx2["po"], po_register=reg2, master_approved_pos=master["approved_pos"], emails=[]
    )
    assert "same_revision_content_changed:rev_2" in recon["integrity_warnings"]
    assert recon["approval_status"] == "unapproved_pending_human"


def test_e2e_case2_upload_documents_to_po_reconstruction_and_proposed_fact(tmp_path):
    import pytest

    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints.web import create_app

    app = create_app(str(tmp_path / "case2_e2e.sqlite"))
    client = TestClient(app)

    pr_id = client.post(
        "/api/payment-requests",
        json={
            "supplier_id": "SUP-VN-ANPHU",
            "invoice_ref": "INV-APG-2611",
            "amount": "19090.00",
            "currency": "USD",
            "due_basis": "against_copy_bl",
            "transaction_id": "TX-2026-0002",
        },
    ).json()["payment_request"]["id"]

    case2 = json.loads((FIX / "case2_mismatch.json").read_text(encoding="utf-8"))
    files = [
        ("files", (f"{key}.pdf", render_pdf(key, case2[key], case2), "application/pdf"))
        for key in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction")
    ]
    up = client.post(f"/api/payment-requests/{pr_id}/documents", files=files)
    assert up.status_code == 200, up.text
    run_id = up.json()["run"]["run_id"]
    assert up.json()["run"]["decision"] == "blocked"

    st = app.state.engine.store.load(run_id, "t-harbourline")

    def model(system, messages, tools):
        called = [b["name"] for m in messages if m["role"] == "assistant" for b in m["content"] if b.get("type") == "tool_use"]
        if "select_skill" not in called:  # INT-03: skill tools become visible only after activation
            return ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-003", reason="OBL-COM price mismatch")])
        if "compare_po_revisions" not in called:
            return ModelTurn(tool_calls=[call("compare_po_revisions"), call("search_emails", query="PL-220 5.95")], tokens_in=500)
        if "propose_fact" not in called:
            return ModelTurn(
                tool_calls=[
                    call("propose_fact", field_name="unit_price", value="5.95", source_ref="email:e2-2",
                         rationale="Email e2-2 agrees PL-220 at USD 5.95; awaiting human PO register update"),
                    call("create_task", owner_role="merchandiser", closes="OBL-COM",
                         title="Confirm PO revision for PL-220 at 5.95", evidence_refs=["DOC-023", "email:e2-2"]),
                ],
                tokens_in=500,
            )
        return ModelTurn(
            tool_calls=[call("finish", summary="Price mismatch backed by email:e2-2; pending human confirmation.",
                             outcome="waiting_external", evidence_refs=["DOC-023", "email:e2-2"])],
            tokens_in=300,
        )

    res = evaluate(st, app.state.engine.store, provider=PolicyProvider(model))
    assert "SKILL-003" in res["skills"]
    assert res["gate_after"] == "BLOCKED"
    assert res["facts"][0]["value"] == "5.95"
    assert res["facts"][0]["status"] == "pending_human_confirmation"
