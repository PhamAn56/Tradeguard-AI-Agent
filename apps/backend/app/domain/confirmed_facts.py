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

# Line-item fields that MUST bind to a known SKU/subject in PO/Invoice lines
LINE_ITEM_FACT_FIELDS: frozenset[str] = frozenset({"unit_price", "qty"})

# Commercial fields that MUST bind to a server-side document ID and exact revision
DOC_REVISION_REQUIRED_FIELDS: frozenset[str] = frozenset(
    {
        "unit_price",
        "qty",
        "po_revision",
        "incoterms",
        "total",
        "amount_due",
        "currency",
        "delivery_date",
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


def _value_variants(value: Any) -> list[str]:
    """Build normalized text forms of a proposed value for evidence relevance verification."""
    raw = str(value).strip()
    if not raw:
        return []
    variants = {raw.lower()}
    try:
        from decimal import Decimal, InvalidOperation  # noqa: PLC0415

        dec = Decimal(raw.replace(",", ""))
        norm = format(dec.normalize(), "f")
        variants.add(norm.lower())
        variants.add(f"{dec:.2f}")
        variants.add(f"{dec:,.2f}")
        if dec == dec.to_integral_value():
            variants.add(str(int(dec)))
            variants.add(f"{int(dec):,}")
    except (InvalidOperation, ValueError):
        pass
    return [v for v in variants if v]


def validate_confirmed_fact_for_context(
    fact: HumanConfirmedFact,
    *,
    tenant_id: str,
    transaction_id: str,
    current_snapshot_hash: str,
    expected_doc_revisions: Optional[dict[str, int]] = None,
    known_subjects: Optional[set[str]] = None,
    known_evidence_refs: Optional[set[str]] = None,
    evidence_contents: Optional[dict[str, str]] = None,
    require_strict_bindings: bool = True,
) -> None:
    """Validate tenant, transaction, snapshot, document registry, revision, subject, and evidence relevance."""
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
    if require_strict_bindings and fact.field in LINE_ITEM_FACT_FIELDS:
        if not (fact.subject and fact.subject.strip()):
            raise ConfirmedFactError(
                f"line-item field '{fact.field}' requires a non-empty subject (SKU)",
                code="missing_subject",
            )
    if known_subjects is not None and fact.subject and fact.subject not in known_subjects:
        raise ConfirmedFactError(
            f"unknown subject/SKU '{fact.subject}' for confirmed fact",
            code="unknown_subject",
        )
    if expected_doc_revisions is not None:
        if fact.doc_id:
            if fact.doc_id not in expected_doc_revisions:
                raise ConfirmedFactError(
                    f"unknown document '{fact.doc_id}' not in server-side document registry",
                    code="unknown_document",
                )
            if fact.doc_revision is None:
                raise ConfirmedFactError(
                    f"missing required doc_revision for document '{fact.doc_id}'",
                    code="missing_revision",
                )
            expected_rev = expected_doc_revisions[fact.doc_id]
            if fact.doc_revision != expected_rev:
                raise ConfirmedFactError(
                    f"document revision mismatch for '{fact.doc_id}': expected {expected_rev}, got {fact.doc_revision}",
                    code="revision_mismatch",
                )
        elif require_strict_bindings and fact.field in DOC_REVISION_REQUIRED_FIELDS:
            raise ConfirmedFactError(
                f"field '{fact.field}' requires server-verified doc_id and doc_revision binding",
                code="missing_document_binding",
            )
    if known_evidence_refs is not None:
        if fact.source_ref not in known_evidence_refs:
            raise ConfirmedFactError(
                f"unknown evidence reference '{fact.source_ref}' not resolved in server-side registry",
                code="unknown_evidence",
            )
        if fact.doc_id and not fact.source_ref.startswith("email:") and fact.source_ref != fact.doc_id:
            raise ConfirmedFactError(
                f"mismatched evidence: source_ref '{fact.source_ref}' does not match bound doc_id '{fact.doc_id}'",
                code="mismatched_evidence",
            )
    if evidence_contents is not None:
        ev_text = evidence_contents.get(fact.source_ref)
        if not isinstance(ev_text, str) or not ev_text.strip():
            raise ConfirmedFactError(
                f"evidence '{fact.source_ref}' has no verifiable server-side content",
                code="unknown_evidence",
            )
        ev_lower = ev_text.lower()
        if fact.subject and fact.subject.strip().lower() not in ev_lower:
            raise ConfirmedFactError(
                f"mismatched evidence: '{fact.source_ref}' does not reference subject '{fact.subject}'",
                code="mismatched_evidence",
            )
        val_variants = _value_variants(fact.proposed_value)
        if val_variants and not any(v in ev_lower for v in val_variants):
            raise ConfirmedFactError(
                f"mismatched evidence: '{fact.source_ref}' does not support proposed value '{fact.proposed_value}'",
                code="mismatched_evidence",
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
    known_evidence_refs: Optional[set[str]] = None,
    evidence_contents: Optional[dict[str, str]] = None,
    require_strict_bindings: bool = True,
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
            known_evidence_refs=known_evidence_refs,
            evidence_contents=evidence_contents,
            require_strict_bindings=require_strict_bindings,
        )
        validated.append(fact.model_dump(mode="json"))

    out = copy.deepcopy(payload)
    out["_confirmed_supporting_facts"] = validated
    # Invariant: NEVER flip po.approved or overwrite extracted document values
    return out
