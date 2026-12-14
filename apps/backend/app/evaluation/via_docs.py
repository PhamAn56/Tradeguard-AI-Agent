"""Run labelled cases through the real document path: render -> read/OCR -> extract -> assemble -> agent.

Gives (a) field-level extraction accuracy against the ground-truth context and
(b) end-to-end decisions vs labels. SYNTHETIC documents: this proves the pipeline
works on clean template documents; real supplier layouts need A03 samples.
"""

from __future__ import annotations

import copy
from decimal import Decimal, InvalidOperation
from typing import Any

from app.agents.orchestrator.graph import Engine, default_registry
from app.repositories.store import RunStore
from app.documents.normalization.assemble import assemble
from app.documents.extraction.extract import extract
from app.documents.parsers.synthetic_render import render_case
from app.engines.normalize import norm_text
from app.evaluation.benchmark import _non_pass_rules

NOT_REPRESENTABLE = {"low_confidence_price"}  # confidence is an extraction artefact, not printable

HEADER = {
    "po": ["po_number", "currency", "incoterms", "total"],
    "invoice": ["invoice_number", "shipment_ref", "currency", "incoterms", "total"],
    "packing_list": ["invoice_ref", "shipment_ref", "consignee", "packages", "net_weight_kg", "gross_weight_kg"],
    "bill_of_lading": ["bl_number", "shipment_ref", "consignee", "packages", "gross_weight_kg"],
    "payment_instruction": ["beneficiary_name", "account_number", "bank_name", "swift", "currency", "amount"],
}
LINE_FIELDS = ["qty", "unit", "unit_price", "amount"]


def master_from_case(ctx: dict) -> dict:
    po = ctx.get("po") or {}
    m: dict[str, Any] = {"tenant_id": ctx["tenant_id"], "suppliers": [], "approved_pos": [],
                         "beneficiary_changes": ctx.get("beneficiary_changes", []), "config": ctx.get("config")}
    vb = ctx.get("verified_beneficiary")
    names = [vb["beneficiary_name"]] if vb else []
    if ctx.get("payment_instruction"):
        names.append(ctx["payment_instruction"]["beneficiary_name"]["value"])
    m["suppliers"].append({"supplier_id": ctx["supplier_id"], "names": names,
                           **({"verified_beneficiary": vb} if vb else {}),
                           "payment_terms": ctx.get("payment_terms")})
    if po.get("approved"):
        m["approved_pos"].append({"po_number": po["po_number"]["value"], "version": po.get("version", 1),
                                  "supplier_id": ctx["supplier_id"], "approved_by": po.get("approved_by"),
                                  "payment_terms": ctx.get("payment_terms")})
    if not m["config"]:
        m.pop("config")
    return m


def _same(a: Any, b: Any) -> bool:
    va = a.get("value") if isinstance(a, dict) else a
    vb = b.get("value") if isinstance(b, dict) else b
    if va is None or vb is None:
        return va is None and vb is None
    try:
        return Decimal(str(va)) == Decimal(str(vb))
    except (InvalidOperation, ValueError):
        return norm_text(str(va)) == norm_text(str(vb))


def field_accuracy(truth: dict, got: dict) -> tuple[int, int, list[str]]:
    ok = tot = 0
    wrong: list[str] = []
    for key, fields in HEADER.items():
        t, g = truth.get(key), got.get(key)
        if not t:
            continue
        for f in fields:
            if f not in t:
                continue
            tot += 1
            if g and _same(t[f], g.get(f)):
                ok += 1
            else:
                wrong.append(f"{key}.{f}")
        for i, tl in enumerate(t.get("lines", [])):
            gl = (g or {}).get("lines", [])
            gl = gl[i] if i < len(gl) else {}
            for f in LINE_FIELDS:
                if f not in tl:
                    continue
                tot += 1
                if _same(tl[f], gl.get(f)):
                    ok += 1
                else:
                    wrong.append(f"{key}.lines[{i}].{f}")
    return ok, tot, wrong


def run_via_documents(cases: list[dict], fmt: str = "pdf") -> dict:
    eng = Engine(store=RunStore(), registry=default_registry(backoff_s=0))
    ok_f = tot_f = 0
    status_ok = n = 0
    mismatches, field_errors = [], []
    for case in cases:
        if case["scenario"] in NOT_REPRESENTABLE:
            continue
        n += 1
        ctx = copy.deepcopy(case["context"])
        files = render_case(ctx, fmt)
        extracted = [extract(b, name) for name, b in files.items()]
        got, _, _ = assemble(extracted, ctx["tenant_id"], master_from_case(ctx), transaction_id=ctx["transaction_id"])
        o, t, wrong = field_accuracy(ctx, got)
        ok_f, tot_f = ok_f + o, tot_f + t
        if wrong:
            field_errors.append({"case": case["case_id"], "fields": wrong})
        st = eng.run(got, force=True)
        d = st.get("decision")
        pred = _non_pass_rules(d) if d else {"<run failed>"}
        if d and d["status"] == case["expected_status"]:
            status_ok += 1
        if not d or pred != set(case["expected_rules"]) or d["status"] != case["expected_status"]:
            mismatches.append({"case": case["case_id"], "scenario": case["scenario"],
                               "expected": case["expected_rules"], "predicted": sorted(pred),
                               "expected_status": case["expected_status"], "status": d and d["status"],
                               "errors": st.get("errors")})
    return {"format": fmt, "N_cases": n, "fields_checked": tot_f, "fields_correct": ok_f,
            "field_accuracy": round(ok_f / tot_f, 4) if tot_f else None,
            "status_accuracy": round(status_ok / n, 4) if n else None,
            "field_errors": field_errors, "mismatches": mismatches}
