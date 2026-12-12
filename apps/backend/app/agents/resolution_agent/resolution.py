"""F02 -- turn open findings into tasks and draft requests (never sent automatically).

Deterministic templates filled only with values from the findings and their evidence,
so an explanation can never state something the check did not find. Drafts are
grouped by recipient. Anything about bank details goes through the channel on file,
never by replying to the email that carried the instruction.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

# rule -> (owner role, recipient, action, line template)
T: dict[str, tuple[str, str, str, str]] = {
    "DOC-001": ("Buyer merchandiser", "internal", "Approve the PO revision in the approval register, or obtain the approved revision",
                "The PO version received is not the approved version."),
    "DOC-002": ("Supplier export team", "supplier", "Ask for an invoice that quotes the approved PO number",
                "The invoice does not quote our PO {expected} (it shows {actual})."),
    "DOC-010": ("Supplier export team", "supplier", "Ask for an invoice in the PO currency",
                "The invoice currency is {actual}; the PO is in {expected}."),
    "DOC-011": ("Supplier export team", "supplier", "Confirm or correct the Incoterms",
                "The invoice states {actual}; the PO states {expected}."),
    "DOC-020": ("Supplier export team", "supplier", "Ask which PO line this item belongs to, or remove it",
                "{subject}: this item is not on the approved PO."),
    "DOC-021": ("Supplier export team", "supplier", "Ask for an invoice within the open PO quantity",
                "{subject}: invoiced quantity {actual}, open quantity {expected}."),
    "DOC-022": ("Supplier export team", "supplier", "Ask for the PO unit of measure",
                "{subject}: unit {actual} cannot be converted to the PO unit {expected}."),
    "DOC-023": ("Supplier export team", "supplier", "Ask for the invoice at the PO price, or a price amendment signed by the buyer",
                "{subject}: unit price {actual}, approved PO price {expected}."),
    "DOC-024": ("Supplier export team", "supplier", "Ask for a corrected line amount",
                "{subject}: line amount {actual} does not equal quantity x price ({expected})."),
    "DOC-025": ("Supplier export team", "supplier", "Ask for a corrected invoice total",
                "Invoice total {actual} does not equal the sum of lines ({expected})."),
    "DOC-026": ("Supplier export team", "supplier", "Ask for a corrected invoice; do not pay above the PO value",
                "Invoice total {actual} exceeds the remaining PO value ({expected})."),
    "SHP-001": ("Forwarder / carrier", "forwarder", "Reconcile package count between packing list and B/L",
                "Packing list shows {expected} packages, the B/L shows {actual}."),
    "SHP-002": ("Forwarder / carrier", "forwarder", "Reconcile gross weight between packing list and B/L",
                "Gross weight on the packing list is {expected} kg, on the B/L {actual} kg."),
    "SHP-003": ("Supplier export team", "supplier", "Ask for a corrected packing list",
                "Net weight {actual} kg is above gross weight."),
    "SHP-004": ("Forwarder / carrier", "forwarder", "Confirm the consignee and amend the B/L if needed",
                "Consignee on the B/L is {actual}; packing list shows {expected}."),
    "SHP-005": ("Supplier export team", "supplier", "Confirm the shipment / invoice reference across documents",
                "References do not match: {actual}."),
    "SHP-006": ("Supplier export team", "supplier", "Reconcile packing list quantities with the invoice",
                "{subject}: packing list quantity {actual}, invoice quantity {expected}."),
    "SHP-010": ("Supplier export team", "supplier", "Request the missing document",
                "Missing document: {subject}."),
    "SHP-011": ("AP", "internal", "Check whether the contract allows payment against a draft B/L; otherwise wait for the final B/L",
                "Only a draft B/L has been received."),
    "PAY-001": ("AP", "internal", "Verify the supplier's bank details through the vendor-master process before any payment",
                "No verified bank details on file for this supplier."),
    "PAY-002": ("AP", "callback", "Call the supplier on the number in the vendor master and confirm the account",
                "The account in the payment instruction ({actual}) differs from the verified account ({expected})."),
    "PAY-003": ("AP", "callback", "Confirm the beneficiary name with the supplier on the known number",
                "Beneficiary name {actual} differs from the verified name {expected}."),
    "PAY-004": ("AP", "callback", "Confirm the bank with the supplier on the known number",
                "Bank SWIFT {actual} differs from the verified {expected}."),
    "PAY-005": ("AP", "internal", "Pay in the invoice currency or obtain a written currency change",
                "Payment currency {actual} differs from {expected}."),
    "PAY-006": ("AP", "internal", "Pay the balance due under the T/T terms",
                "Requested amount {actual}; balance due under the terms is {expected}."),
    "PAY-007": ("AP", "callback", "Treat the instruction as unverified; confirm by phone on the known number",
                "The instruction came from {actual}, not a known supplier domain ({expected})."),
    "PAY-008": ("Finance", "internal", "Confirm the deposit was received before paying the balance",
                "Deposit receipt is not confirmed."),
    "SYS-001": ("TradeGuard admin", "internal", "Re-run the check; do not pay on an incomplete check",
                "A check did not complete: {subject}."),
}

RECIPIENT_LABEL = {
    "supplier": "Supplier (reply on the existing order thread)",
    "forwarder": "Forwarder / carrier",
    "callback": "Supplier by PHONE on the number in the vendor master (do not reply to the instruction email)",
    "internal": "Internal (AP / buyer team)",
}


def _fill(tpl: str, f: dict) -> str:
    return tpl.format(expected=f.get("expected") or "—", actual=f.get("actual") or "—",
                      subject=f.get("subject") or "this item")


def build_resolution(state: dict, task_state: dict[str, dict] | None = None) -> dict[str, Any]:
    task_state = task_state or {}
    d = state.get("decision") or {}
    ctx = state.get("context") or {}
    inv = ((ctx.get("invoice") or {}).get("invoice_number") or {}).get("value") or "—"
    po = ((ctx.get("po") or {}).get("po_number") or {}).get("value") or "—"
    tasks, groups = [], OrderedDict()
    for f in d.get("findings", []):
        if f["outcome"] == "pass" or f["severity"] == "info":
            continue
        owner, rcpt, action, tpl = T.get(f["rule_id"], ("AP", "internal", "Review this finding", "{subject}"))
        if f["outcome"] == "abstain":
            action = "Check the source document by hand (data missing or unclear), then decide"
            rcpt = "internal" if rcpt != "callback" else rcpt
        key = f"{f['rule_id']}|{f.get('subject') or ''}"
        line = _fill(tpl, f) if f["outcome"] == "fail" else f"{f['message']} ({f.get('subject') or 'document'})."
        refs = ", ".join(f"{e['doc_id']} v{e['doc_version']}" + (f" p{e['page']}" if e.get("page") else "")
                         for e in f.get("evidence", [])[:3])
        st = task_state.get(key, {})
        tasks.append({"task_id": key, "rule_id": f["rule_id"], "severity": f["severity"], "owner": owner,
                      "recipient": rcpt, "action": action, "detail": line, "evidence": refs,
                      "status": st.get("status", "open"), "note": st.get("note"), "by": st.get("by"), "at": st.get("at")})
        groups.setdefault(rcpt, []).append((line, refs))

    drafts = []
    for rcpt, items in groups.items():
        if rcpt == "internal":
            continue
        bullets = "\n".join(f"{i}. {line}" + (f" [ref: {refs}]" if refs else "") for i, (line, refs) in enumerate(items, 1))
        if rcpt == "callback":
            body = (f"CALL SCRIPT — use the phone number in the vendor master, not any number in the email.\n\n"
                    f"Order {po}, invoice {inv}. We received a payment instruction that differs from our records:\n"
                    f"{bullets}\n\nAsk the supplier to read their account number, beneficiary name and SWIFT to you. "
                    f"Do not read ours out first. Record who answered and when. If they did not send the instruction, "
                    f"stop the payment and alert your manager.")
            subject = f"Call script — verify bank details for {inv}"
        else:
            body = (f"Dear team,\n\nWe are reviewing invoice {inv} against our PO {po} before payment and found the "
                    f"following points:\n\n{bullets}\n\nPlease send corrected documents, or confirm in writing if the "
                    f"difference was agreed with our merchandiser. We will process payment once the documents match.\n\n"
                    f"Best regards,")
            subject = f"{inv} / {po}: documents to correct before payment"
        drafts.append({"recipient": rcpt, "to": RECIPIENT_LABEL[rcpt], "subject": subject, "body": body,
                       "items": len(items)})
    open_n = sum(1 for t in tasks if t["status"] in ("open", "requested"))
    return {"tasks": tasks, "drafts": drafts, "open_tasks": open_n,
            "note": "Drafts are never sent by TradeGuard. Copy, review and send them yourself."}


TASK_STATUSES = ("open", "requested", "resolved", "waived")
