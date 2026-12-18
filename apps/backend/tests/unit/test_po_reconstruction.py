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
