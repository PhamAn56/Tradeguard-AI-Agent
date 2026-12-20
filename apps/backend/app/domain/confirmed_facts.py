"""TASK B (S1-05, S1-06, INT-07): Human-confirmed Supporting Facts Contract & Lineage.

Explicitly distinguishes four data layers:
  1. ``extracted_document`` — untrusted values extracted from uploaded PDFs/XLSX/scans.
  2. ``agent_proposed`` — untrusted commercial proposals produced by Skills (e.g. SKILL-003).
  3. ``human_confirmed_supporting`` — commercial facts confirmed by an authorized human role
     with evidence, snapshot, and document-revision binding.
  4. ``trusted_master`` — server-side verified supplier master, approved PO register,
     payment history, and policy config.

Hard financial safety invariants:
  * Email or proposed facts can NEVER confirm bank account, SWIFT, verified beneficiary,
    payment history, approval authority, or turn an unapproved PO into an approved PO.
  * Original extracted document values and audit lineage are NEVER overwritten.
  * Applying confirmed commercial facts to alter S4 rule verdicts requires explicit S4
    policy approval (``blocked_by_policy_review`` for rule overrides); S1 supplies the
    validated contract, lineage, and snapshot-bound attachment.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Commercial fields eligible for human-confirmed supporting facts (aligned with S3 case_tools)
COMMERCIAL_CONFIRMABLE_FIELDS: frozenset[str] = frozenset(
    {
        "unit_price",
        "qty",
        "total",
        "incoterms",
        "currency",
        "packages",
        "package_count",
        "gross_weight",
        "gross_weight_kg",
        "net_weight",
        "net_weight_kg",
        "po_revision",
        "delivery_date",
        "amount_due",
        "shipment_ref",
    }
)

# Strictly forbidden fields: can NEVER be confirmed via email or proposed facts
FORBIDDEN_FACT_FIELDS: frozenset[str] = frozenset(
    {
        "account_number",
        "bank_account",
        "iban",
        "swift",
        "beneficiary_name",
        "verified_beneficiary",
        "beneficiary_change",
        "payment_history",
        "approval_authority",
        "approved",
        "po_approved",
        "approved_by",
    }
)

ALLOWED_COMMERCIAL_CONFIRMATION_ROLES: frozenset[str] = frozenset(
    {"merchandiser", "controller", "finance_manager", "cfo"}
)


class ConfirmedFactError(ValueError):
    """Raised when a human-confirmed fact violates safety, role, tenant, or snapshot rules."""

    def __init__(self, message: str, *, code: str = "invalid_confirmed_fact") -> None:
        super().__init__(message)
        self.code = code


class HumanConfirmedFact(BaseModel):
    """Canonical S1 contract for a human-confirmed supporting commercial fact."""

    model_config = ConfigDict(extra="forbid")

    fact_id: str = Field(min_length=1, max_length=120)
    tenant_id: str = Field(min_length=1, max_length=120)
    transaction_id: str = Field(min_length=1, max_length=120)
    run_id: Optional[str] = Field(default=None, max_length=120)
    field: str = Field(min_length=1, max_length=80)
    subject: Optional[str] = Field(default=None, max_length=120)  # e.g. SKU / line-item key
    proposed_value: Any
    previous_value: Optional[Any] = None
    source_ref: str = Field(min_length=1, max_length=240)
    confirmed_by: str = Field(min_length=1, max_length=120)
    confirmed_role: str = Field(min_length=1, max_length=40)
    confirmed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    snapshot_hash: str = Field(min_length=8, max_length=128)
    doc_id: Optional[str] = Field(default=None, max_length=120)
    doc_revision: Optional[int] = None
    fact_layer: Literal["human_confirmed_supporting"] = "human_confirmed_supporting"
    status: Literal["active", "revoked"] = "active"
    revoked_by: Optional[str] = None
    revoked_reason: Optional[str] = None

    @field_validator("field")
    @classmethod
    def _validate_field(cls, v: str) -> str:
        norm = v.strip().lower()
        if norm in FORBIDDEN_FACT_FIELDS or any(
            tok in norm for tok in ("bank", "account", "swift", "iban", "beneficiary", "payment_history", "approv")
        ):
            raise ValueError(f"field '{v}' is forbidden for email/proposed fact confirmation")
        if norm not in COMMERCIAL_CONFIRMABLE_FIELDS:
            raise ValueError(f"field '{v}' is not in COMMERCIAL_CONFIRMABLE_FIELDS")
        return norm

    @field_validator("confirmed_role")
    @classmethod
    def _validate_role(cls, v: str) -> str:
        role = v.strip().lower()
        if role not in ALLOWED_COMMERCIAL_CONFIRMATION_ROLES:
            raise ValueError(f"role '{v}' is not authorized to confirm commercial facts")
        return role


def validate_confirmed_fact_for_context(
    fact: HumanConfirmedFact,
    *,
    tenant_id: str,
    transaction_id: str,
    current_snapshot_hash: str,
    expected_doc_revisions: Optional[dict[str, int]] = None,
    known_subjects: Optional[set[str]] = None,
) -> None:
    """Validate tenant, transaction, snapshot, revision, and subject integrity."""
    if fact.status != "active":
        raise ConfirmedFactError(f"fact '{fact.fact_id}' is revoked", code="fact_revoked")
    if fact.tenant_id != tenant_id:
        raise ConfirmedFactError("cross-tenant confirmed fact rejected", code="cross_tenant")
    if fact.transaction_id != transaction_id:
        raise ConfirmedFactError("transaction_id mismatch on confirmed fact", code="transaction_mismatch")
    if fact.snapshot_hash != current_snapshot_hash:
        raise ConfirmedFactError(
            "stale confirmed fact: snapshot_hash does not match current verification snapshot",
            code="stale_snapshot",
        )
    if expected_doc_revisions and fact.doc_id:
        expected_rev = expected_doc_revisions.get(fact.doc_id)
        if expected_rev is not None and fact.doc_revision != expected_rev:
            raise ConfirmedFactError(
                f"document revision mismatch for '{fact.doc_id}': expected {expected_rev}, got {fact.doc_revision}",
                code="revision_mismatch",
            )
    if known_subjects is not None and fact.subject and fact.subject not in known_subjects:
        raise ConfirmedFactError(
            f"unknown subject/SKU '{fact.subject}' for confirmed fact",
            code="unknown_subject",
        )


def attach_confirmed_facts_to_context(
    payload: dict[str, Any],
    facts: list[HumanConfirmedFact],
    *,
    tenant_id: str,
    transaction_id: str,
    current_snapshot_hash: str,
    expected_doc_revisions: Optional[dict[str, int]] = None,
    known_subjects: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Attach validated human-confirmed supporting facts without mutating source documents or PO approval.

    Preserves original extracted fields and audit lineage under ``_confirmed_supporting_facts``.
    """
    validated: list[dict[str, Any]] = []
    for fact in facts:
        validate_confirmed_fact_for_context(
            fact,
            tenant_id=tenant_id,
            transaction_id=transaction_id,
            current_snapshot_hash=current_snapshot_hash,
            expected_doc_revisions=expected_doc_revisions,
            known_subjects=known_subjects,
        )
        validated.append(fact.model_dump(mode="json"))

    out = copy.deepcopy(payload)
    out["_confirmed_supporting_facts"] = validated
    # Invariant: NEVER flip po.approved or overwrite extracted document values
    return out
