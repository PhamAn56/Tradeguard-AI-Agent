"""Rule catalog v1 (draft for A04).

Each rule has a stable ID, a default severity and a version. A04 owns the
business decision on which rules exist and how severe they are; this file is
the executable form. Change a rule's logic -> bump its version.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.schemas.transaction import Severity

CATALOG_VERSION = "v1-draft-2026-12-10"


@dataclass(frozen=True)
class Rule:
    rule_id: str
    check: str
    title: str
    severity: Severity
    version: str = "1"


_RULES = [
    # ---- E01 document_check: PO vs Invoice --------------------------------
    Rule("DOC-001", "document", "Approved PO baseline exists", Severity.CRITICAL),
    Rule("DOC-002", "document", "Invoice references the PO", Severity.MAJOR),
    Rule("DOC-010", "document", "Currency PO = Invoice", Severity.CRITICAL),
    Rule("DOC-011", "document", "Incoterms PO = Invoice", Severity.MAJOR),
    Rule("DOC-020", "document", "Invoice line matches exactly one PO line", Severity.MAJOR),
    Rule("DOC-021", "document", "Invoiced qty within PO remaining qty", Severity.MAJOR),
    Rule("DOC-022", "document", "Unit compatible with PO", Severity.MAJOR),
    Rule("DOC-023", "document", "Unit price = PO price (within tolerance)", Severity.MAJOR),
    Rule("DOC-024", "document", "Line amount = qty x unit price", Severity.MAJOR),
    Rule("DOC-025", "document", "Invoice total = sum of lines", Severity.MAJOR),
    Rule("DOC-026", "document", "Invoice total within PO remaining value", Severity.CRITICAL),
    # ---- E02 shipment_check: PL vs B/L + completeness ---------------------
    Rule("SHP-001", "shipment", "Package count PL = B/L", Severity.MAJOR),
    Rule("SHP-002", "shipment", "Gross weight PL = B/L (within tolerance)", Severity.MAJOR),
    Rule("SHP-003", "shipment", "Net weight <= gross weight", Severity.MINOR),
    Rule("SHP-004", "shipment", "Consignee PL = B/L", Severity.MAJOR),
    Rule("SHP-005", "shipment", "Shipment reference consistent across documents", Severity.MAJOR),
    Rule("SHP-006", "shipment", "PL qty per item = Invoice qty", Severity.MAJOR),
    Rule("SHP-010", "shipment", "Required documents present", Severity.MAJOR),
    Rule("SHP-011", "shipment", "B/L is final, not draft", Severity.MAJOR),
    # ---- E03 payment_check: beneficiary + T/T terms ------------------------
    Rule("PAY-001", "payment", "Verified beneficiary baseline exists", Severity.CRITICAL),
    Rule("PAY-002", "payment", "Account number = verified account", Severity.CRITICAL),
    Rule("PAY-003", "payment", "Beneficiary name = verified name", Severity.MAJOR),
    Rule("PAY-004", "payment", "SWIFT/bank = verified bank", Severity.CRITICAL),
    Rule("PAY-005", "payment", "Payment currency = invoice currency", Severity.MAJOR),
    Rule("PAY-006", "payment", "Payment amount = amount due under T/T terms", Severity.MAJOR),
    Rule("PAY-007", "payment", "Instruction sender domain is on file", Severity.MAJOR),
    Rule("PAY-008", "payment", "Deposit received when terms require it", Severity.MAJOR),
    # ---- System: a check tool could not run -> never silently "ready" --------
    Rule("SYS-001", "system", "Check tool completed", Severity.CRITICAL),
]

RULES: dict[str, Rule] = {r.rule_id: r for r in _RULES}


def get(rule_id: str) -> Rule:
    return RULES[rule_id]
