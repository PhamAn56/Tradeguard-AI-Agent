"""S1-01 Shared V2 Data Contracts (BRD v1.3 §6.1, §6.2, §7, §9, §25.1).

Reuses V1 contracts (`TransactionContext`, `Evidence`, `Sourced`, `Finding`, etc.)
from ``app.schemas.transaction`` without breaking V1 compatibility, and adds the
shared V2 wire/domain contracts agreed across S1–S4:

* ``PaymentRequestCreate`` / ``PaymentRequest``
* ``PaymentHistoryStatus`` / ``PaymentHistoryEntry`` / ``PaymentHistorySnapshot``
* ``GroundedField``
* ``ObligationId`` / ``ObligationStatus`` / ``ObligationRecord`` (wire contract aligned with S4)
* ``SkillResult``
* ``TraceEvent``
* ``ServerContextMetadata`` (explicit trusted vs. untrusted boundary metadata)

Monetary amounts always use ``Decimal`` (serialized as decimal strings).
Missing values are always ``None`` — never defaulted to ``0``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

from app.schemas.transaction import (  # noqa: F401 -- re-exported for shared consumers
    CheckConfig,
    DocType,
    Evidence,
    Finding,
    Outcome,
    PaymentTerms,
    Severity,
    Sourced,
    TransactionContext,
    VerifiedBeneficiary,
)

V2_CONTRACT_VERSION = "2.0.0"


class TrustLevel(str, Enum):
    TRUSTED = "trusted"
    UNTRUSTED = "untrusted"


class PaymentHistoryStatus(str, Enum):
    """Explicit tri-state for server-side payment history (BRD v1.3 §8.4, RULE-036).

    * ``UNKNOWN``: no server-side payment history record exists for the invoice.
      OBL-AMT / RULE-036 MUST NOT pass.
    * ``CONFIRMED_NONE``: Controller/AP explicitly confirmed no prior payment or
      deposit exists for this invoice (valid for OBL-AMT / RULE-036).
    * ``RECORDED``: one or more prior payments/deposits are recorded on server.
    """

    UNKNOWN = "UNKNOWN"
    CONFIRMED_NONE = "CONFIRMED_NONE"
    RECORDED = "RECORDED"


class PaymentHistoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_id: str
    supplier_id: str
    invoice_ref: str
    amount: Decimal
    currency: str
    kind: str = "payment"  # deposit | payment | adjustment
    paid_at: Optional[datetime] = None
    source: str
    confirmed_by: str
    confirmed_at: datetime
    transaction_id: Optional[str] = None
    payment_request_id: Optional[str] = None

    @field_validator("amount")
    @classmethod
    def _validate_amount(cls, v: Decimal) -> Decimal:
        if v < Decimal("0"):
            raise ValueError("payment history amount must be non-negative")
        return v

    @field_validator("currency")
    @classmethod
    def _upper_currency(cls, v: str) -> str:
        return v.strip().upper()

    @field_serializer("amount")
    def _serialize_amount(self, v: Decimal) -> str:
        return str(v)


class PaymentHistorySnapshot(BaseModel):
    """Server-side payment history state for (tenant, supplier, invoice, currency).

    Shared interface for S4 OBL-AMT / RULE-036.
    """

    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    supplier_id: str
    invoice_ref: str
    currency: str
    status: PaymentHistoryStatus = PaymentHistoryStatus.UNKNOWN
    entries: list[PaymentHistoryEntry] = Field(default_factory=list)
    source: Optional[str] = None
    confirmed_by: Optional[str] = None
    confirmed_at: Optional[datetime] = None
    trust_level: TrustLevel = TrustLevel.TRUSTED

    @property
    def has_valid_provenance(self) -> bool:
        """True only when both server-verified source and confirming identity are present."""
        return bool(self.source and self.source.strip() and self.confirmed_by and self.confirmed_by.strip())

    @property
    def total_paid_amount(self) -> Optional[Decimal]:
        """Return None when UNKNOWN, Decimal('0') when CONFIRMED_NONE, or sum of recorded entries."""
        if self.status == PaymentHistoryStatus.UNKNOWN:
            return None
        if self.status == PaymentHistoryStatus.CONFIRMED_NONE:
            return Decimal("0")
        return sum((e.amount for e in self.entries), Decimal("0"))


class PaymentRequestCreate(BaseModel):
    """Strict client allowlist for creating a Payment Request (BRD §6.2, §25.1).

    Client may ONLY supply invoice_ref, supplier_id, amount, currency, due_basis
    (and optional transaction_id / idempotency_key). Server-side fields such as
    beneficiary_ref, created_by, verified_beneficiary, approved PO baseline,
    payment history, or policy/config are strictly rejected (extra='forbid').
    """

    model_config = ConfigDict(extra="forbid")

    supplier_id: str = Field(min_length=1, max_length=120)
    invoice_ref: str = Field(min_length=1, max_length=120)
    amount: Decimal
    currency: str = Field(min_length=3, max_length=10)
    due_basis: str = Field(min_length=1, max_length=120)
    transaction_id: Optional[str] = Field(default=None, max_length=120)
    idempotency_key: Optional[str] = Field(default=None, max_length=120)

    @field_validator("amount")
    @classmethod
    def _positive_amount(cls, v: Decimal) -> Decimal:
        if v <= Decimal("0"):
            raise ValueError("payment request amount must be greater than 0")
        return v

    @field_validator("currency")
    @classmethod
    def _upper_currency(cls, v: str) -> str:
        return v.strip().upper()


class PaymentRequest(BaseModel):
    """Primary control unit in TradeGuard V2 (BRD §6.1, §25.1)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    tenant_id: str
    supplier_id: str
    invoice_ref: str
    amount: Decimal
    currency: str
    due_basis: str
    beneficiary_ref: Optional[str] = None  # server-side only (from Verified Supplier Master)
    created_by: str  # server-side only
    created_at: datetime
    updated_at: Optional[datetime] = None
    transaction_id: Optional[str] = None
    idempotency_key: Optional[str] = None
    linked_batch_ids: list[str] = Field(default_factory=list)
    linked_run_ids: list[str] = Field(default_factory=list)
    documents_hash: Optional[str] = None
    master_hash: Optional[str] = None
    policy_hash: Optional[str] = None
    history_hash: Optional[str] = None
    duplicate_context_hash: Optional[str] = None
    confirmed_facts_hash: Optional[str] = None
    snapshot_schema_version: str = "v2.1"
    trust_level: TrustLevel = TrustLevel.UNTRUSTED

    @field_serializer("amount")
    def _serialize_amount(self, v: Decimal) -> str:
        return str(v)


class GroundedField(BaseModel):
    """BRD §25.1 ``field`` contract with verbatim grounding flag (RULE-039)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    value: Optional[Any] = None  # missing is None, never defaulted to 0
    doc_id: str
    doc_version: int = 1
    page: Optional[int] = None
    source_text: Optional[str] = None
    confidence: Optional[float] = None
    grounded: bool = False
    abstained: bool = False
    trust_level: TrustLevel = TrustLevel.UNTRUSTED


class ObligationId(str, Enum):
    """Shared wire enum aligned with S4 ``app.policies.catalog.Obligation``.

    Single Source of Truth rule: once S4 merges ``app.policies.catalog`` into ``main``,
    re-export ``Obligation`` from ``app.policies.catalog`` here so only one enum exists.
    """

    OBL_PR = "OBL-PR"
    OBL_BASE = "OBL-BASE"
    OBL_COM = "OBL-COM"
    OBL_SHP = "OBL-SHP"
    OBL_AMT = "OBL-AMT"
    OBL_BEN = "OBL-BEN"


class ObligationStatus(str, Enum):
    """Shared wire enum aligned with S4 ``app.policies.ledger.ObligationStatus``.

    Single Source of Truth rule: once S4 merges ``app.policies.ledger`` into ``main``,
    re-export ``ObligationStatus`` from ``app.policies.ledger`` here so only one enum exists.
    """

    PENDING = "PENDING"
    PASSED = "PASSED"
    FAILED = "FAILED"
    ABSTAIN = "ABSTAIN"
    STALE = "STALE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    WAIVED = "WAIVED"


class ObligationRecord(BaseModel):
    """BRD §25.1 ``obligation`` shared wire contract (S4 owns ledger evaluation)."""

    model_config = ConfigDict(extra="forbid")

    id: ObligationId
    status: ObligationStatus
    rule_results: list[Any] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    input_fingerprint: Optional[str] = None
    rule_version: Optional[str] = None
    policy_version: Optional[str] = None
    waiver_id: Optional[str] = None


class SkillStatus(str, Enum):
    COMPLETED = "COMPLETED"
    NEEDS_INPUT = "NEEDS_INPUT"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    ABSTAIN = "ABSTAIN"
    FAILED = "FAILED"


class SkillResult(BaseModel):
    """BRD §25.1 ``skill_result`` shared contract (S1 & S3 Skills)."""

    model_config = ConfigDict(extra="forbid")

    skill_id: str
    version: str
    status: SkillStatus
    proposed_facts: list[dict[str, Any]] = Field(default_factory=list)
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    reason: Optional[str] = None


class TraceEvent(BaseModel):
    """BRD §25.1 ``trace_event`` shared contract (S2 Harness & S3 Agent)."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    step: int
    skill_id: Optional[str] = None
    tool: str
    allowed: bool
    ms: int
    tokens_in: Optional[int] = None
    tokens_out: Optional[int] = None
    reason: Optional[str] = None
    at: Optional[datetime] = None


class PaymentRequestAlignment(BaseModel):
    """Deterministic alignment facts between a PaymentRequest and assembled docs/history.

    S1 supplies these verified facts to S4 Policy Gate; S1 does NOT compute V2 READY.
    """

    model_config = ConfigDict(extra="forbid")

    pr_amount: Decimal
    invoice_total: Optional[Decimal] = None
    amount_matches_invoice: Optional[bool] = None
    pr_currency: str
    invoice_currency: Optional[str] = None
    currency_matches_invoice: Optional[bool] = None
    pr_supplier_id: str
    assembled_supplier_id: Optional[str] = None
    supplier_matches: Optional[bool] = None
    pr_invoice_ref: str
    invoice_number: Optional[str] = None
    invoice_ref_matches: Optional[bool] = None
    due_basis: str
    payment_history_status: PaymentHistoryStatus = PaymentHistoryStatus.UNKNOWN
    mismatches: list[str] = Field(default_factory=list)

    @field_serializer("pr_amount", "invoice_total")
    def _serialize_decimals(self, v: Optional[Decimal]) -> Optional[str]:
        return str(v) if v is not None else None


class ServerContextMetadata(BaseModel):
    """Server-side trust metadata attached when building a verified context."""

    model_config = ConfigDict(extra="forbid")

    payment_request_id: Optional[str] = None
    documents_hash: Optional[str] = None
    master_hash: str
    policy_hash: str
    history_hash: str
    duplicate_context_hash: Optional[str] = None
    confirmed_facts_hash: Optional[str] = None
    snapshot_schema_version: str = "v2.1"
    verification_snapshot_id: Optional[str] = None
    snapshot_hash: str
    v2_readiness_status: str = "NOT_ASSESSED"  # S4 Policy Gate owns V2 READY computation
    pending_v2_obligations: list[str] = Field(default_factory=lambda: ["OBL-PR", "OBL-AMT"])
    payment_request: Optional[PaymentRequest] = None
    payment_history: Optional[PaymentHistorySnapshot] = None
    pr_alignment: Optional[PaymentRequestAlignment] = None
    trust_boundaries: dict[str, TrustLevel] = Field(
        default_factory=lambda: {
            "documents": TrustLevel.UNTRUSTED,
            "emails": TrustLevel.UNTRUSTED,
            "client_payload": TrustLevel.UNTRUSTED,
            "verified_beneficiary": TrustLevel.TRUSTED,
            "approved_po_register": TrustLevel.TRUSTED,
            "payment_terms": TrustLevel.TRUSTED,
            "payment_history": TrustLevel.TRUSTED,
            "policy_config": TrustLevel.TRUSTED,
        }
    )
    stale: bool = False
    stale_reasons: list[str] = Field(default_factory=list)
