"""S1-06 PO Reconstruction Skill (SKILL-003, BRD v1.3 §11.2, §25.2).

Reconstructs the effective Purchase Order timeline across base POs, uploaded
revisions (``version_history`` in document registry), trusted approval registers,
and related emails.

Safety invariants:
* Never approves PO revisions or modifies the approval register.
* Unconfirmed changes remain ``unapproved_pending_human``.
* Never sets Readiness to ``READY``.
* Uses ``verify_email_evidence`` (S1-05) for commercial facts only; never bank fields.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from app.documents.extraction.grounding import verify_email_evidence
from app.engines.normalize import norm_code
from app.schemas.transaction import Evidence
from app.schemas.v2_contracts import SkillResult, SkillStatus


def _val(x: Any) -> Any:
    return x.get("value") if isinstance(x, dict) and "value" in x else x


def _dec(x: Any) -> Optional[Decimal]:
    v = _val(x)
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v).strip().replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


def _line_map(lines: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for idx, ln in enumerate(lines or [], start=1):
        key = str(ln.get("sku") or ln.get("line_id") or idx).strip().upper()
        out[key] = {
            "sku": ln.get("sku") or key,
            "qty": _dec(ln.get("qty")),
            "unit_price": _dec(ln.get("unit_price")),
            "amount": _dec(ln.get("amount")),
        }
    return out


def _diff_lines(
    base_lines: list[dict[str, Any]],
    target_lines: list[dict[str, Any]],
    *,
    source_label: str,
) -> list[dict[str, Any]]:
    base = _line_map(base_lines)
    target = _line_map(target_lines)
    diffs: list[dict[str, Any]] = []
    for sku in sorted(set(base) | set(target)):
        b = base.get(sku)
        t = target.get(sku)
        if b is None and t is not None:
            diffs.append({"sku": sku, "source": source_label, "change": "added",
                          "new_qty": str(t["qty"]) if t["qty"] is not None else None,
                          "new_unit_price": str(t["unit_price"]) if t["unit_price"] is not None else None})
            continue
        if t is None and b is not None:
            diffs.append({"sku": sku, "source": source_label, "change": "removed",
                          "old_qty": str(b["qty"]) if b["qty"] is not None else None,
                          "old_unit_price": str(b["unit_price"]) if b["unit_price"] is not None else None})
            continue
        assert b is not None and t is not None
        qty_changed = b["qty"] is not None and t["qty"] is not None and b["qty"] != t["qty"]
        price_changed = b["unit_price"] is not None and t["unit_price"] is not None and b["unit_price"] != t["unit_price"]
        if qty_changed or price_changed:
            diffs.append({
                "sku": sku,
                "source": source_label,
                "change": "modified",
                "qty_changed": qty_changed,
                "old_qty": str(b["qty"]) if b["qty"] is not None else None,
                "new_qty": str(t["qty"]) if t["qty"] is not None else None,
                "unit_price_changed": price_changed,
                "old_unit_price": str(b["unit_price"]) if b["unit_price"] is not None else None,
                "new_unit_price": str(t["unit_price"]) if t["unit_price"] is not None else None,
            })
    return diffs


def reconstruct_po_timeline(
    *,
    po_doc: Optional[dict[str, Any]],
    invoice_doc: Optional[dict[str, Any]] = None,
    po_register: Optional[dict[str, Any]] = None,
    master_approved_pos: Optional[list[dict[str, Any]]] = None,
    emails: Optional[list[dict[str, Any]]] = None,
) -> tuple[dict[str, Any], SkillResult]:
    """Reconstruct PO revision timeline, line/total diffs, email evidence, and unapproved proposals."""
    po = po_doc or {}
    inv = invoice_doc or {}
    po_num = str(_val(po.get("po_number")) or "").strip()
    po_doc_id = po.get("doc_id") or "po-unknown"
    approved_set = {
        (norm_code(r.get("po_number")), int(r.get("version", 1)))
        for r in (master_approved_pos or [])
    }

    # 1. Build version timeline from document registry version_history (or current PO fallback)
    timeline: list[dict[str, Any]] = []
    history_entries: list[dict[str, Any]] = []
    for did, reg in (po_register or {}).items():
        if isinstance(reg, dict) and reg.get("doc_type") == "PO":
            for snap in reg.get("version_history") or []:
                history_entries.append({**snap, "doc_id": did})

    if history_entries:
        history_entries.sort(key=lambda s: int(s.get("document_version") or s.get("version") or 1))
        for snap in history_entries:
            doc_ver = int(snap.get("document_version") or snap.get("version") or 1)
            flds = snap.get("fields") or {}
            raw_rev = snap.get("po_revision")
            if raw_rev is None:
                rv = _val(flds.get("revision"))
                raw_rev = int(rv) if rv is not None and str(rv).strip().isdigit() else None
            po_rev = int(raw_rev) if raw_rev is not None else None
            snap_po_num = str(_val(flds.get("po_number")) or po_num).strip()
            # Approval MUST match business po_revision (never upload document_version)
            is_approved = po_rev is not None and (norm_code(snap_po_num), po_rev) in approved_set
            timeline.append({
                "doc_id": snap.get("doc_id", po_doc_id),
                "version": doc_ver,
                "document_version": doc_ver,
                "po_revision": po_rev,
                "sha256": snap.get("sha256"),
                "po_number": snap_po_num or None,
                "currency": _val(flds.get("currency")),
                "total": str(_dec(flds.get("total"))) if _dec(flds.get("total")) is not None else None,
                "line_count": len(snap.get("lines") or []),
                "approval_status": "approved" if is_approved else "unapproved_pending_human",
            })
    elif po:
        doc_ver = int(po.get("document_version") or po.get("version") or po.get("doc_version") or 1)
        po_rev_raw = po.get("po_revision")
        if po_rev_raw is None and po.get("approved") and po.get("version") is not None:
            po_rev_raw = po.get("version")
        po_rev = int(po_rev_raw) if po_rev_raw is not None else None
        is_approved = po_rev is not None and (
            bool(po.get("approved")) or (norm_code(po_num), po_rev) in approved_set
        )
        timeline.append({
            "doc_id": po_doc_id,
            "version": doc_ver,
            "document_version": doc_ver,
            "po_revision": po_rev,
            "po_number": po_num or None,
            "currency": _val(po.get("currency")),
            "total": str(_dec(po.get("total"))) if _dec(po.get("total")) is not None else None,
            "line_count": len(po.get("lines") or []),
            "approval_status": "approved" if is_approved else "unapproved_pending_human",
        })

    # 2. Compute diffs & revision integrity warnings across PO uploads and PO vs Invoice
    line_item_diffs: list[dict[str, Any]] = []
    currency_changes: list[dict[str, Any]] = []
    total_changes: list[dict[str, Any]] = []
    integrity_warnings: list[str] = []

    if any(t["po_revision"] is None for t in timeline):
        integrity_warnings.append("missing_po_revision")

    seen_by_rev: dict[int, dict[str, Any]] = {}
    max_seen_rev: Optional[int] = None
    for idx, (snap, t_entry) in enumerate(zip(history_entries, timeline)):
        rev = t_entry["po_revision"]
        if rev is not None:
            if max_seen_rev is not None and rev < max_seen_rev:
                integrity_warnings.append(f"older_revision_reuploaded:rev_{rev}_after_rev_{max_seen_rev}")
            max_seen_rev = rev if max_seen_rev is None else max(max_seen_rev, rev)
            if rev in seen_by_rev and seen_by_rev[rev].get("sha256") != snap.get("sha256"):
                prev_snap = seen_by_rev[rev]
                same_rev_diffs = _diff_lines(prev_snap.get("lines") or [], snap.get("lines") or [], source_label=f"same_rev_{rev}")
                prev_tot = _dec((prev_snap.get("fields") or {}).get("total"))
                curr_tot = _dec((snap.get("fields") or {}).get("total"))
                if same_rev_diffs or (prev_tot is not None and curr_tot is not None and prev_tot != curr_tot):
                    integrity_warnings.append(f"same_revision_content_changed:rev_{rev}")
            else:
                seen_by_rev[rev] = snap

    for prev, curr in zip(history_entries, history_entries[1:]):
        label = f"doc_v{prev.get('document_version') or prev.get('version')}_to_v{curr.get('document_version') or curr.get('version')}"
        line_item_diffs.extend(_diff_lines(prev.get("lines") or [], curr.get("lines") or [], source_label=label))
        c1, c2 = _val((prev.get("fields") or {}).get("currency")), _val((curr.get("fields") or {}).get("currency"))
        if c1 and c2 and str(c1).upper() != str(c2).upper():
            currency_changes.append({"source": label, "old": c1, "new": c2})
        t1, t2 = _dec((prev.get("fields") or {}).get("total")), _dec((curr.get("fields") or {}).get("total"))
        if t1 is not None and t2 is not None and t1 != t2:
            total_changes.append({"source": label, "old": str(t1), "new": str(t2)})

    if po and inv:
        line_item_diffs.extend(_diff_lines(po.get("lines") or [], inv.get("lines") or [], source_label="po_vs_invoice"))
        pc, ic = _val(po.get("currency")), _val(inv.get("currency"))
        if pc and ic and str(pc).upper() != str(ic).upper():
            currency_changes.append({"source": "po_vs_invoice", "old": pc, "new": ic})
        pt, it = _dec(po.get("total")), _dec(inv.get("total"))
        if pt is not None and it is not None and pt != it:
            total_changes.append({"source": "po_vs_invoice", "old": str(pt), "new": str(it)})

    # 3. Correlate related emails and build unapproved commercial fact proposals
    changed_skus = {d["sku"] for d in line_item_diffs if d.get("sku")}
    related_emails: list[dict[str, Any]] = []
    proposed_facts: list[dict[str, Any]] = []
    evidence: list[Evidence] = []

    for em in emails or []:
        hay = " ".join(str(em.get(k, "")) for k in ("subject", "body", "from", "to")).lower()
        matches_po = bool(po_num and po_num.lower() in hay)
        matches_sku = any(sku.lower() in hay for sku in changed_skus)
        if not (matches_po or matches_sku):
            continue
        eid = str(em.get("email_id") or "unknown")
        related_emails.append({
            "email_id": eid,
            "date": em.get("date"),
            "from": em.get("from"),
            "subject": em.get("subject"),
            "untrusted_snippet": str(em.get("body") or "")[:300],
        })
        evidence.append(Evidence(doc_id=f"email:{eid}", doc_version=1, page=1, snippet=str(em.get("subject") or "")[:160]))

        # Ground commercial unit_price or qty proposals from email (never bank fields)
        for diff in line_item_diffs:
            if diff.get("source") != "po_vs_invoice":
                continue
            sku = diff["sku"]
            if sku.lower() not in hay:
                continue
            if diff.get("unit_price_changed") and diff.get("new_unit_price"):
                gf = verify_email_evidence(
                    field_name="unit_price",
                    value=diff["new_unit_price"],
                    email_body=str(em.get("body") or ""),
                    email_id=eid,
                )
                if gf.grounded:
                    proposed_facts.append({
                        "field_name": "unit_price",
                        "sku": sku,
                        "old_value": diff["old_unit_price"],
                        "proposed_value": diff["new_unit_price"],
                        "source_ref": f"email:{eid}",
                        "status": "unapproved_pending_human",
                    })
            if diff.get("qty_changed") and diff.get("new_qty"):
                gf = verify_email_evidence(
                    field_name="qty",
                    value=diff["new_qty"],
                    email_body=str(em.get("body") or ""),
                    email_id=eid,
                )
                if gf.grounded:
                    proposed_facts.append({
                        "field_name": "qty",
                        "sku": sku,
                        "old_value": diff["old_qty"],
                        "proposed_value": diff["new_qty"],
                        "source_ref": f"email:{eid}",
                        "status": "unapproved_pending_human",
                    })

    # Deduplicate proposed_facts keeping latest email reference
    dedup_facts: dict[tuple[str, str, str], dict[str, Any]] = {}
    for pf in proposed_facts:
        dedup_facts[(pf["field_name"], pf["sku"], pf["proposed_value"])] = pf
    proposed_facts = list(dedup_facts.values())

    has_unapproved = (
        any(t["approval_status"] != "approved" for t in timeline)
        or bool(line_item_diffs)
        or bool(currency_changes)
        or bool(total_changes)
        or bool(integrity_warnings)
    )
    overall_approval_status = "unapproved_pending_human" if has_unapproved else "approved"

    reconstruction = {
        "po_number": po_num or None,
        "timeline": timeline,
        "line_item_diffs": line_item_diffs,
        "currency_changes": currency_changes,
        "total_changes": total_changes,
        "integrity_warnings": integrity_warnings,
        "related_email_evidence": related_emails,
        "proposed_facts": proposed_facts,
        "approval_status": overall_approval_status,
    }

    skill_result = SkillResult(
        skill_id="SKILL-003",
        version="0.2.0",
        status=SkillStatus.NEEDS_HUMAN if has_unapproved else SkillStatus.COMPLETED,
        proposed_facts=proposed_facts,
        tasks=(
            [
                {
                    "owner_role": "merchandiser",
                    "action": "Confirm PO revision in approval register",
                    "status": "unapproved_pending_human",
                }
            ]
            if proposed_facts
            else []
        ),
        evidence=evidence,
        reason=(
            "PO discrepancies or unapproved revisions require human confirmation in the PO approval register"
            if has_unapproved
            else "PO matches approved baseline with no commercial discrepancies"
        ),
    )
    return reconstruction, skill_result
