"""Data contracts for the TradeGuard core checks.

PROVISIONAL: this mirrors what B01 (schema, owner An) is expected to define.
Field names are the contract between D02 (context builder) and E01-E04/F01.
When B01 is finalised, align this file and bump SCHEMA_VERSION.

Every extracted value is wrapped in ``Sourced`` so that each finding can point
back to the document, version and page it came from. A missing value is
``value=None`` -- never a guessed default.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Generic, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "0.1.0-provisional"

T = TypeVar("T")


# --------------------------------------------------------------------------- #
# Evidence / sourced values
# --------------------------------------------------------------------------- #
class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    doc_id: str
    doc_version: int = 1
    page: Optional[int] = None
    field: Optional[str] = None
    snippet: Optional[str] = None


class Sourced(BaseModel, Generic[T]):
    """A value plus where it came from and how sure extraction was.

    Accepts a bare value in JSON for convenience: ``"qty": 100`` becomes
    ``Sourced(value=100)``.
    """

    value: Optional[T] = None
    source: Optional[Evidence] = None
    confidence: Optional[float] = None  # None = not reported by extractor
    grounded: Optional[bool] = None  # S1-05 RULE-039 verbatim grounding status
    abstained: Optional[bool] = None  # True when grounding failed -> human review

    @model_validator(mode="before")
    @classmethod
    def _wrap_bare(cls, data: Any) -> Any:
        if isinstance(data, (dict, BaseModel)):  # already structured (incl. empty = missing)
            return data
        return {"value": data}

    @property
    def missing(self) -> bool:
        return self.value is None or (isinstance(self.value, str) and not self.value.strip())


def S(value: Any = None, **kw: Any) -> Sourced:  # small helper for tests
    return Sourced(value=value, **kw)


# --------------------------------------------------------------------------- #
# Documents
# --------------------------------------------------------------------------- #
class DocType(str, Enum):
    PO = "PO"
    INVOICE = "INVOICE"
    PACKING_LIST = "PACKING_LIST"
    BILL_OF_LADING = "BILL_OF_LADING"
    CERT_OF_ORIGIN = "CERT_OF_ORIGIN"
    PAYMENT_INSTRUCTION = "PAYMENT_INSTRUCTION"
    OTHER = "OTHER"


class LineItem(BaseModel):
    line_id: Optional[str] = None
    sku: Optional[str] = None
    aliases: list[str] = Field(default_factory=list)  # other codes for the same item
    description: Optional[str] = None
    qty: Sourced[Decimal] = Field(default_factory=Sourced)
    unit: Sourced[str] = Field(default_factory=Sourced)
    unit_price: Sourced[Decimal] = Field(default_factory=Sourced)
    amount: Sourced[Decimal] = Field(default_factory=Sourced)


class BaseDoc(BaseModel):
    doc_id: str
    tenant_id: str
    doc_type: DocType
    version: int = 1


class PurchaseOrder(BaseDoc):
    doc_type: DocType = DocType.PO
    po_number: Sourced[str] = Field(default_factory=Sourced)
    approved: bool = False  # set by D02 from approval record, never inferred from "latest"
    approved_by: Optional[str] = None
    supplier_id: Optional[str] = None
    currency: Sourced[str] = Field(default_factory=Sourced)
    incoterms: Sourced[str] = Field(default_factory=Sourced)
    lines: list[LineItem] = Field(default_factory=list)
    total: Sourced[Decimal] = Field(default_factory=Sourced)


class Invoice(BaseDoc):
    doc_type: DocType = DocType.INVOICE
    invoice_number: Sourced[str] = Field(default_factory=Sourced)
    po_refs: list[str] = Field(default_factory=list)
    shipment_ref: Sourced[str] = Field(default_factory=Sourced)
    currency: Sourced[str] = Field(default_factory=Sourced)
    incoterms: Sourced[str] = Field(default_factory=Sourced)
    lines: list[LineItem] = Field(default_factory=list)
    total: Sourced[Decimal] = Field(default_factory=Sourced)


class PackingList(BaseDoc):
    doc_type: DocType = DocType.PACKING_LIST
    invoice_ref: Sourced[str] = Field(default_factory=Sourced)
    shipment_ref: Sourced[str] = Field(default_factory=Sourced)
    consignee: Sourced[str] = Field(default_factory=Sourced)
    packages: Sourced[int] = Field(default_factory=Sourced)
    net_weight_kg: Sourced[Decimal] = Field(default_factory=Sourced)
    gross_weight_kg: Sourced[Decimal] = Field(default_factory=Sourced)
    lines: list[LineItem] = Field(default_factory=list)  # qty per SKU


class BillOfLading(BaseDoc):
    doc_type: DocType = DocType.BILL_OF_LADING
    bl_number: Sourced[str] = Field(default_factory=Sourced)
    shipment_ref: Sourced[str] = Field(default_factory=Sourced)
    consignee: Sourced[str] = Field(default_factory=Sourced)
    packages: Sourced[int] = Field(default_factory=Sourced)
    gross_weight_kg: Sourced[Decimal] = Field(default_factory=Sourced)
    is_draft: bool = False


class SupportingDoc(BaseDoc):
    """Any other document whose presence matters (C/O, insurance, ...)."""


class PaymentInstruction(BaseDoc):
    doc_type: DocType = DocType.PAYMENT_INSTRUCTION
    beneficiary_name: Sourced[str] = Field(default_factory=Sourced)
    account_number: Sourced[str] = Field(default_factory=Sourced)
    bank_name: Sourced[str] = Field(default_factory=Sourced)
    swift: Sourced[str] = Field(default_factory=Sourced)
    currency: Sourced[str] = Field(default_factory=Sourced)
    amount: Sourced[Decimal] = Field(default_factory=Sourced)
    channel: Optional[str] = None  # email | portal | letter | chat
    sender_email: Optional[str] = None
    received_at: Optional[datetime] = None


# --------------------------------------------------------------------------- #
# Master data (verified outside the agent)
# --------------------------------------------------------------------------- #
class VerifiedBeneficiary(BaseModel):
    supplier_id: str
    beneficiary_name: str
    account_number: str
    swift: Optional[str] = None
    bank_name: Optional[str] = None
    currency: Optional[str] = None
    allowed_email_domains: list[str] = Field(default_factory=list)
    verified_at: Optional[datetime] = None
    verified_by: Optional[str] = None
    method: Optional[str] = None  # e.g. "callback to number on file"


class BeneficiaryChange(BaseModel):
    """A requested change of bank details and the state of its verification."""

    supplier_id: str
    new_account_number: str
    new_swift: Optional[str] = None
    new_beneficiary_name: Optional[str] = None
    callback_done: bool = False
    callback_phone_source: Optional[str] = None  # must be from master, not from the email
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None

    @property
    def verified(self) -> bool:
        return bool(self.callback_done and self.approved_by)


class PaymentTerms(BaseModel):
    method: str = "TT"
    deposit_pct: Decimal = Decimal("0")
    deposit_received: Optional[bool] = None
    balance_condition: Optional[str] = None  # e.g. "against copy B/L"


class PaidKind(str, Enum):
    DEPOSIT = "deposit"
    PAYMENT = "payment"
    UNSUPPORTED = "unsupported"  # adjustment / refund / credit note: sign unknown, amount_check abstains


class PaidItem(BaseModel):
    kind: PaidKind = PaidKind.PAYMENT
    amount: Decimal
    currency: str
    paid_at: Optional[datetime] = None
    reference: Optional[str] = None


class PaymentRequestView(BaseModel):
    """Engine view of a Payment Request (BRD 6.1, 25.1), NOT the canonical contract: that is
    ``app.schemas.v2_contracts.PaymentRequest`` (S1). Built only by ``app.policies.payment_context``.
    Every field is Optional so an incomplete request can be represented and failed by RULE-035;
    a missing value is None, never 0. Server-side data."""

    id: Optional[str] = None
    supplier_id: Optional[str] = None
    invoice_ref: Optional[str] = None
    amount: Optional[Decimal] = None
    currency: Optional[str] = None
    due_basis: Optional[str] = None
    beneficiary_ref: Optional[str] = None
    created_by: Optional[str] = None


class PaymentHistoryView(BaseModel):
    """Engine view of the Payment History (BRD 6.1), NOT the canonical contract: that is
    ``app.schemas.v2_contracts.PaymentHistorySnapshot`` (S1). What the system knows was already paid
    for one invoice, or an explicit confirmation that nothing was. An absent record is not the same
    as "nothing paid" (RULE-036). Built only by ``app.policies.payment_context``."""

    invoice_ref: str
    paid_items: list[PaidItem] = Field(default_factory=list)
    confirmed_none_paid: bool = False
    source: Optional[str] = None
    confirmed_by: Optional[str] = None
    confirmed_at: Optional[datetime] = None


# --------------------------------------------------------------------------- #
# Transaction context (output of D02, input of all checks)
# --------------------------------------------------------------------------- #
class CheckConfig(BaseModel):
    qty_tolerance_pct: Decimal = Decimal("0")
    price_tolerance_pct: Decimal = Decimal("0")
    amount_abs_tolerance: Decimal = Decimal("0.01")
    weight_tolerance_pct: Decimal = Decimal("0.5")
    partial_shipment_allowed: bool = True
    required_documents: list[DocType] = Field(
        default_factory=lambda: [DocType.INVOICE, DocType.PACKING_LIST, DocType.BILL_OF_LADING]
    )
    co_required: bool = False
    min_confidence: float = 0.80
    name_similarity_review: float = 0.85  # below exact, above this -> review


class TransactionContext(BaseModel):
    tenant_id: str
    transaction_id: str
    supplier_id: Optional[str] = None
    po: Optional[PurchaseOrder] = None  # the APPROVED PO version
    prior_invoiced_qty: dict[str, Decimal] = Field(default_factory=dict)  # PO line key -> qty already billed
    prior_invoiced_amount: Decimal = Decimal("0")
    invoice: Optional[Invoice] = None
    packing_list: Optional[PackingList] = None
    bill_of_lading: Optional[BillOfLading] = None
    supporting_docs: list[SupportingDoc] = Field(default_factory=list)
    payment_instruction: Optional[PaymentInstruction] = None
    verified_beneficiary: Optional[VerifiedBeneficiary] = None
    beneficiary_changes: list[BeneficiaryChange] = Field(default_factory=list)
    payment_terms: PaymentTerms = Field(default_factory=PaymentTerms)
    # S4-04, server-side data (never trusted from a client): None means "not provided", not "none".
    payment_request: Optional[PaymentRequestView] = None
    payment_history: Optional[PaymentHistoryView] = None
    other_payment_requests: Optional[list[PaymentRequestView]] = None  # lookup result; None = not looked up
    config: CheckConfig = Field(default_factory=CheckConfig)

    def all_docs(self) -> list[BaseDoc]:
        docs: list[Optional[BaseDoc]] = [
            self.po, self.invoice, self.packing_list, self.bill_of_lading, self.payment_instruction,
        ]
        return [d for d in docs if d is not None] + list(self.supporting_docs)


# --------------------------------------------------------------------------- #
# Findings and decisions
# --------------------------------------------------------------------------- #
class Severity(str, Enum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"
    INFO = "info"


class Outcome(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    ABSTAIN = "abstain"  # data missing / ambiguous / low confidence -> human review


class Finding(BaseModel):
    rule_id: str
    rule_version: str
    check: str  # document | shipment | payment
    outcome: Outcome
    severity: Severity
    message: str
    subject: Optional[str] = None  # e.g. line key, field name
    expected: Optional[str] = None
    actual: Optional[str] = None
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: Optional[float] = None
    reason_code: Optional[str] = None  # missing_field | low_confidence | ambiguous | mismatch | ...

    @property
    def key(self) -> tuple:
        return (self.rule_id, self.subject or "")


class ReadinessStatus(str, Enum):
    NOT_ASSESSED = "not_assessed"  # nothing (or not enough) was verified: never implies READY
    READY = "ready_for_approval"
    NEEDS_REVIEW = "needs_review"
    BLOCKED = "blocked"


class StopReason(str, Enum):
    """Why a run stopped (BRD v1.3 section 12). Only the Harness sets it; it never improves readiness."""

    GOAL_COMPLETED = "GOAL_COMPLETED"
    WAITING_FOR_EVIDENCE = "WAITING_FOR_EVIDENCE"
    WAITING_FOR_HUMAN = "WAITING_FOR_HUMAN"
    POLICY_DENIED = "POLICY_DENIED"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    NO_PROGRESS = "NO_PROGRESS"
    SYSTEM_FAILURE = "SYSTEM_FAILURE"


class CallbackChecklistItem(BaseModel):
    step: str
    done: bool = False


class Decision(BaseModel):
    status: ReadinessStatus
    reasons: list[str]
    findings: list[Finding]
    counts: dict[str, int]
    callback_checklist: list[CallbackChecklistItem] = Field(default_factory=list)
    rule_catalog_version: str
