"""S1-02 Trusted Data Boundary (BRD v1.3 §0.1 BUG-01/03, §6.2).

Enforces strict allowlist validation (``extra="forbid"``) at both top-level and
nested document levels on client-submitted transaction payloads.

Rules:
* Client may ONLY submit untrusted transaction/document fields.
* Client MUST NEVER submit server-owned fields: ``verified_beneficiary``,
  ``beneficiary_changes``, ``payment_terms``, ``payment_history``,
  ``prior_invoiced_qty``, ``prior_invoiced_amount``, ``config``, ``policy``,
  ``policy_profile``, ``tolerances``, ``po.approved``, ``po.approved_by``,
  ``po.supplier_id``, or trust metadata (``trust_level``, ``source_trust``,
  ``verified``, ``approved_override``).
* Rejected requests raise ``TrustedBoundaryError`` with explicit violation paths
  (never silently stripped or ignored).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Generic, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.schemas.transaction import DocType

T = TypeVar("T")

FORBIDDEN_TOP_LEVEL_FIELDS: frozenset[str] = frozenset(
    {
        "verified_beneficiary",
        "supplier_master",
        "po_approval_register",
        "approved_po_baseline",
        "beneficiary_changes",
        "payment_terms",
        "payment_history",
        "prior_invoiced_qty",
        "prior_invoiced_amount",
        "config",
        "policy",
        "policy_profile",
        "tolerances",
        "trust_level",
        "source_trust",
        "verified",
        "beneficiary_ref",
        "created_by",
    }
)

FORBIDDEN_NESTED_FIELDS: frozenset[str] = frozenset(
    {
        "approved",
        "approved_by",
        "approved_at",
        "approved_override",
        "verified",
        "verified_by",
        "verified_at",
        "verified_beneficiary",
        "server_verified",
        "trusted",
        "grounded",
        "abstained",
        "waived",
        "waiver_id",
        "callback_done",
        "trust_level",
        "source_trust",
        "policy",
        "policy_profile",
        "config",
        "tolerances",
        "payment_history",
    }
)


class TrustedBoundaryError(ValueError):
    """Raised when a client payload violates the trusted data boundary."""

    def __init__(
        self,
        message: str,
        *,
        forbidden_fields: Optional[list[str]] = None,
        code: str = "trusted_boundary_violation",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.forbidden_fields: list[str] = list(forbidden_fields or [])


# --------------------------------------------------------------------------- #
# Strict client allowlist models (extra="forbid" at every level)
# --------------------------------------------------------------------------- #
class ClientEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str
    doc_version: int = 1
    page: Optional[int] = None
    field: Optional[str] = None
    snippet: Optional[str] = None


class ClientSourced(BaseModel, Generic[T]):
    model_config = ConfigDict(extra="forbid")

    value: Optional[T] = None
    source: Optional[ClientEvidence] = None
    confidence: Optional[float] = None

    @model_validator(mode="before")
    @classmethod
    def _wrap_bare(cls, data: Any) -> Any:
        if isinstance(data, (dict, BaseModel)):
            return data
        return {"value": data}


class ClientLineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_id: Optional[str] = None
    sku: Optional[str] = None
    aliases: list[str] = Field(default_factory=list)
    description: Optional[str] = None
    qty: ClientSourced[Decimal] = Field(default_factory=ClientSourced)
    unit: ClientSourced[str] = Field(default_factory=ClientSourced)
    unit_price: ClientSourced[Decimal] = Field(default_factory=ClientSourced)
    amount: ClientSourced[Decimal] = Field(default_factory=ClientSourced)


class ClientBaseDoc(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str
    tenant_id: str
    doc_type: Optional[DocType] = None
    version: int = 1


class ClientPurchaseOrder(ClientBaseDoc):
    """Untrusted PO document from client: NO approved, approved_by, or supplier_id."""

    doc_type: DocType = DocType.PO
    po_number: ClientSourced[str] = Field(default_factory=ClientSourced)
    currency: ClientSourced[str] = Field(default_factory=ClientSourced)
    incoterms: ClientSourced[str] = Field(default_factory=ClientSourced)
    lines: list[ClientLineItem] = Field(default_factory=list)
    total: ClientSourced[Decimal] = Field(default_factory=ClientSourced)


class ClientInvoice(ClientBaseDoc):
    doc_type: DocType = DocType.INVOICE
    invoice_number: ClientSourced[str] = Field(default_factory=ClientSourced)
    po_refs: list[str] = Field(default_factory=list)
    shipment_ref: ClientSourced[str] = Field(default_factory=ClientSourced)
    currency: ClientSourced[str] = Field(default_factory=ClientSourced)
    incoterms: ClientSourced[str] = Field(default_factory=ClientSourced)
    lines: list[ClientLineItem] = Field(default_factory=list)
    total: ClientSourced[Decimal] = Field(default_factory=ClientSourced)


class ClientPackingList(ClientBaseDoc):
    doc_type: DocType = DocType.PACKING_LIST
    invoice_ref: ClientSourced[str] = Field(default_factory=ClientSourced)
    shipment_ref: ClientSourced[str] = Field(default_factory=ClientSourced)
    consignee: ClientSourced[str] = Field(default_factory=ClientSourced)
    packages: ClientSourced[int] = Field(default_factory=ClientSourced)
    net_weight_kg: ClientSourced[Decimal] = Field(default_factory=ClientSourced)
    gross_weight_kg: ClientSourced[Decimal] = Field(default_factory=ClientSourced)
    lines: list[ClientLineItem] = Field(default_factory=list)


class ClientBillOfLading(ClientBaseDoc):
    doc_type: DocType = DocType.BILL_OF_LADING
    bl_number: ClientSourced[str] = Field(default_factory=ClientSourced)
    shipment_ref: ClientSourced[str] = Field(default_factory=ClientSourced)
    consignee: ClientSourced[str] = Field(default_factory=ClientSourced)
    packages: ClientSourced[int] = Field(default_factory=ClientSourced)
    gross_weight_kg: ClientSourced[Decimal] = Field(default_factory=ClientSourced)
    is_draft: bool = False


class ClientSupportingDoc(ClientBaseDoc):
    doc_type: DocType = DocType.OTHER


class ClientPaymentInstruction(ClientBaseDoc):
    doc_type: DocType = DocType.PAYMENT_INSTRUCTION
    beneficiary_name: ClientSourced[str] = Field(default_factory=ClientSourced)
    account_number: ClientSourced[str] = Field(default_factory=ClientSourced)
    bank_name: ClientSourced[str] = Field(default_factory=ClientSourced)
    swift: ClientSourced[str] = Field(default_factory=ClientSourced)
    currency: ClientSourced[str] = Field(default_factory=ClientSourced)
    amount: ClientSourced[Decimal] = Field(default_factory=ClientSourced)
    channel: Optional[str] = None
    sender_email: Optional[str] = None
    received_at: Optional[datetime] = None


class ClientTransactionSubmission(BaseModel):
    """Strict allowlist schema for client-submitted transaction JSON (POST /api/runs*)."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: Optional[str] = None
    transaction_id: str
    supplier_id: Optional[str] = None
    payment_request_id: Optional[str] = None
    po: Optional[ClientPurchaseOrder] = None
    invoice: Optional[ClientInvoice] = None
    packing_list: Optional[ClientPackingList] = None
    bill_of_lading: Optional[ClientBillOfLading] = None
    supporting_docs: list[ClientSupportingDoc] = Field(default_factory=list)
    payment_instruction: Optional[ClientPaymentInstruction] = None


def _scan_forbidden_keys(obj: Any, prefix: str = "") -> list[str]:
    """Recursively locate server-owned or trust-metadata keys anywhere in a payload."""
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            is_top = prefix == ""
            if (is_top and k in FORBIDDEN_TOP_LEVEL_FIELDS) or (not is_top and k in FORBIDDEN_NESTED_FIELDS):
                found.append(path)
            found.extend(_scan_forbidden_keys(v, path))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            found.extend(_scan_forbidden_keys(item, f"{prefix}[{i}]"))
    return found


def validate_client_submission(payload: Any) -> ClientTransactionSubmission:
    """Validate an untrusted client JSON payload against the strict allowlist.

    Raises ``TrustedBoundaryError`` on any forbidden server-owned field, nested
    approval/trust metadata, or unknown extra field.
    """
    if not isinstance(payload, dict):
        raise TrustedBoundaryError("client payload must be a JSON object")

    forbidden = _scan_forbidden_keys(payload)
    if forbidden:
        raise TrustedBoundaryError(
            f"client payload contains forbidden server-controlled field(s): {', '.join(forbidden)}",
            forbidden_fields=forbidden,
        )

    try:
        return ClientTransactionSubmission.model_validate(payload)
    except ValidationError as err:
        extra_paths = [
            ".".join(str(part) for part in e["loc"])
            for e in err.errors()
            if e.get("type") == "extra_forbidden"
        ]
        if extra_paths:
            raise TrustedBoundaryError(
                f"client payload contains disallowed field(s): {', '.join(extra_paths)}",
                forbidden_fields=extra_paths,
            ) from err
        raise TrustedBoundaryError(f"invalid client submission: {err.errors()[0]['msg']}") from err


def strip_server_fields_for_client(raw: dict[str, Any]) -> dict[str, Any]:
    """Test/fixture helper: remove server-owned fields from a full synthetic fixture.

    NEVER call this on untrusted HTTP request bodies.
    """
    out = {k: v for k, v in raw.items() if k not in FORBIDDEN_TOP_LEVEL_FIELDS}
    if isinstance(out.get("po"), dict):
        po = dict(out["po"])
        for k in ("approved", "approved_by", "approved_at", "supplier_id"):
            po.pop(k, None)
        out["po"] = po
    return out
