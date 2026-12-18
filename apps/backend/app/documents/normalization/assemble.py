"""D02 -- normalise extracted documents and build one TransactionContext.

* identity: a document is (transaction, type, its own number); a new file with the
  same identity but different bytes becomes the next version;
* the PO baseline is approved only if the tenant's approval register lists that
  PO number AND revision -- the newest upload is never assumed approved;
* supplier, verified beneficiary and payment terms come from tenant master data,
  never from the documents being checked;
* two different documents of the same type in one batch -> AssemblyError (ambiguous).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Optional

from app.core.paths import MASTER_DIR
from app.engines.normalize import name_similarity, norm_code

TYPE_KEY = {"PO": "po", "INVOICE": "invoice", "PACKING_LIST": "packing_list",
            "BILL_OF_LADING": "bill_of_lading", "PAYMENT_INSTRUCTION": "payment_instruction"}
MIN_CLASS_CONF = 0.8


class AssemblyError(Exception):
    pass


def load_master(tenant_id: str, folder: Optional[Path] = None) -> dict:
    folder = folder or MASTER_DIR
    p = folder / f"{re.sub(r'[^A-Za-z0-9_-]', '', tenant_id)}.json"
    if not p.exists():
        return {"tenant_id": tenant_id, "suppliers": [], "approved_pos": [], "beneficiary_changes": []}
    m = json.loads(p.read_text(encoding="utf-8"))
    if m.get("tenant_id") != tenant_id:
        raise AssemblyError("master data tenant mismatch")
    return m


def doc_identity(ex: dict) -> str:
    f = ex["fields"]
    v = lambda k: (f.get(k) or {}).get("value") if isinstance(f.get(k), dict) else f.get(k)  # noqa: E731
    t = ex["doc_type"]
    num = {"PO": v("po_number"), "INVOICE": v("invoice_number"), "PACKING_LIST": v("invoice_ref"),
           "BILL_OF_LADING": v("bl_number"), "PAYMENT_INSTRUCTION": v("invoice_ref")}.get(t)
    prefix = {"PO": "po", "INVOICE": "inv", "PACKING_LIST": "pl", "BILL_OF_LADING": "bl",
              "PAYMENT_INSTRUCTION": "pi", "CERT_OF_ORIGIN": "co"}.get(t, "doc")
    ident = re.sub(r"[^A-Za-z0-9-]", "", str(num or ""))[:40].lower()
    if ident.startswith(prefix + "-"):
        return ident
    return f"{prefix}-{ident or ex['sha256'][:10]}".lower()


def _src(sv: Any, doc_id: str, version: int) -> Any:
    if not isinstance(sv, dict):
        return sv
    out = dict(sv)
    s = dict(out.get("source") or {})
    if s:
        s.update(doc_id=doc_id, doc_version=version)
        out["source"] = s
    return out


def _doc_body(ex: dict, key: str, doc_id: str, version: int, tenant: str) -> dict:
    f = {k: _src(v, doc_id, version) for k, v in ex["fields"].items()}
    body: dict[str, Any] = {"doc_id": doc_id, "tenant_id": tenant, "version": version}
    keep = {
        "po": ["po_number", "currency", "incoterms", "total"],
        "invoice": ["invoice_number", "po_refs", "shipment_ref", "currency", "incoterms", "total"],
        "packing_list": ["invoice_ref", "shipment_ref", "consignee", "packages", "net_weight_kg", "gross_weight_kg"],
        "bill_of_lading": ["bl_number", "shipment_ref", "consignee", "packages", "gross_weight_kg"],
        "payment_instruction": ["beneficiary_name", "account_number", "bank_name", "swift", "currency", "amount",
                                "sender_email"],
    }[key]
    for k in keep:
        if k in f and f[k] is not None:
            body[k] = f[k]
    if key in ("po", "invoice", "packing_list"):
        body["lines"] = [{kk: _src(vv, doc_id, version) for kk, vv in l.items()} for l in ex.get("lines", [])]
    if key == "bill_of_lading":
        body["is_draft"] = bool(ex.get("is_draft"))
    if key == "payment_instruction":
        se = body.get("sender_email")
        if isinstance(se, dict):
            se = se.get("value")
            if se is None:
                body.pop("sender_email", None)
            else:
                body["sender_email"] = str(se)
        if body.get("sender_email"):
            body["channel"] = "email"
    return body


def assemble(
    extracted: list[dict],
    tenant_id: str,
    master: dict,
    previous: Optional[dict[str, dict]] = None,
    transaction_id: Optional[str] = None,
) -> tuple[dict, dict[str, dict], list[dict]]:
    """Return (context payload, document registry for this transaction, per-file report).

    previous: registry from earlier batches of the same transaction
              {doc_id: {"versions": [sha, ...], "doc_type": ..., "extracted": {...}}}
    """
    registry: dict[str, dict] = json.loads(json.dumps(previous or {}))
    report: list[dict] = []
    batch_types: dict[str, str] = {}
    for ex in extracted:
        rep = {"filename": ex["filename"], "doc_type": ex["doc_type"], "reader": ex["reader"],
               "classification_confidence": ex["classification_confidence"], "sha256": ex["sha256"]}
        if ex["doc_type"] == "OTHER" or ex["classification_confidence"] < MIN_CLASS_CONF:
            rep["status"] = "unclassified"
            rep["message"] = "Document type not recognised with enough confidence; not used. Check it manually."
            report.append(rep)
            continue
        did = doc_identity(ex)
        if ex["doc_type"] in batch_types and batch_types[ex["doc_type"]] != did:
            raise AssemblyError(f"two different {ex['doc_type']} documents in one batch "
                                f"({batch_types[ex['doc_type']]} and {did}); upload one transaction at a time")
        batch_types[ex["doc_type"]] = did
        # one current document per type: a different number replaces the old one in this transaction
        for old_id in [k for k, r in registry.items() if r["doc_type"] == ex["doc_type"] and k != did]:
            registry.pop(old_id)
        entry = registry.setdefault(did, {"doc_type": ex["doc_type"], "versions": [], "version_history": []})
        if ex["sha256"] not in entry["versions"]:
            entry["versions"].append(ex["sha256"])
            raw_rev = (ex["fields"].get("revision") or {}).get("value") if isinstance(ex["fields"].get("revision"), dict) else ex["fields"].get("revision")
            po_rev = int(raw_rev) if raw_rev is not None and str(raw_rev).strip().isdigit() else None
            entry.setdefault("version_history", []).append(
                {
                    "version": len(entry["versions"]),
                    "document_version": len(entry["versions"]),
                    "po_revision": po_rev,
                    "sha256": ex["sha256"],
                    "filename": ex.get("filename"),
                    "fields": ex.get("fields", {}),
                    "lines": ex.get("lines", []),
                }
            )
        entry["extracted"] = ex
        entry["filename"] = ex["filename"]
        rep.update(doc_id=did, version=len(entry["versions"]),
                   missing_fields=[k for k, v in ex["fields"].items()
                                   if v is None or (isinstance(v, dict) and v.get("value") is None)],
                   low_confidence_fields=[k for k, v in ex["fields"].items() if isinstance(v, dict)
                                          and v.get("confidence") is not None and v["confidence"] < 0.8],
                   status="used")
        report.append(rep)

    ctx: dict[str, Any] = {"tenant_id": tenant_id, "supporting_docs": [], "_files": {}}
    for did, entry in registry.items():
        ex = entry["extracted"]
        version = len(entry["versions"])
        ctx["_files"][did] = {"sha256": entry["versions"][-1], "filename": entry.get("filename"),
                              "reader": ex["reader"], "version": version}
        if ex["doc_type"] == "CERT_OF_ORIGIN":
            ctx["supporting_docs"].append({"doc_id": did, "tenant_id": tenant_id, "doc_type": "CERT_OF_ORIGIN",
                                           "version": version})
            continue
        key = TYPE_KEY[ex["doc_type"]]
        doc_version = version
        po_rev: Optional[int] = None
        if key == "po":
            raw_rev = (ex["fields"].get("revision") or {}).get("value")
            po_rev = int(raw_rev) if raw_rev is not None and str(raw_rev).strip().isdigit() else None
            body = _doc_body(ex, key, did, po_rev if po_rev is not None else doc_version, tenant_id)
            body["document_version"] = doc_version
            body["po_revision"] = po_rev
            ctx[key] = body
        else:
            ctx[key] = _doc_body(ex, key, did, version, tenant_id)

    # ---- PO approval comes from the approval register matched on business po_revision (never upload count)
    po = ctx.get("po")
    approved_rec = None
    if po:
        pon = norm_code((po.get("po_number") or {}).get("value"))
        po_rev_val = po.get("po_revision")
        if po_rev_val is not None:
            for rec in master.get("approved_pos", []):
                if norm_code(rec["po_number"]) == pon and int(rec["version"]) == int(po_rev_val):
                    approved_rec = rec
        po["approved"] = approved_rec is not None
        if approved_rec:
            po["approved_by"] = approved_rec.get("approved_by")
            po["supplier_id"] = approved_rec.get("supplier_id")

    # ---- supplier from approval record, else exact (normalised) name match in master
    supplier_id = approved_rec.get("supplier_id") if approved_rec else None
    if not supplier_id:
        names = []
        for key, fld in (("invoice", "supplier_name"), ("payment_instruction", "beneficiary_name")):
            for did, entry in registry.items():
                if TYPE_KEY.get(entry["doc_type"]) == key:
                    v = (entry["extracted"]["fields"].get(fld) or {})
                    if isinstance(v, dict) and v.get("value"):
                        names.append(v["value"])
        for s in master.get("suppliers", []):
            if any(name_similarity(n, a) == 1.0 for n in names for a in s.get("names", [])):
                supplier_id = s["supplier_id"]
                break
    ctx["supplier_id"] = supplier_id
    sup = next((s for s in master.get("suppliers", []) if s["supplier_id"] == supplier_id), None)
    if sup and sup.get("verified_beneficiary"):
        ctx["verified_beneficiary"] = sup["verified_beneficiary"]
    ctx["beneficiary_changes"] = [c for c in master.get("beneficiary_changes", []) if c.get("supplier_id") == supplier_id]
    terms = (approved_rec or {}).get("payment_terms") or (sup or {}).get("payment_terms")
    if terms:
        ctx["payment_terms"] = terms
    if master.get("config"):
        ctx["config"] = master["config"]

    inv_no = ((ctx.get("invoice") or {}).get("invoice_number") or {}).get("value")
    po_no = ((ctx.get("po") or {}).get("po_number") or {}).get("value")
    ref = re.sub(r"[^A-Za-z0-9-]", "", str(inv_no or po_no or ""))[:40]
    ctx["transaction_id"] = transaction_id or f"TX-{ref or 'UNKNOWN'}"
    return ctx, registry, report
