"""S1-05 Evidence Grounding Verifier (RULE-039, RULE-040, BRD v1.3 §8.5, §25.2).

Independently verifies extracted fields against the actual system-read document
text (``ReadResult`` from parser/OCR). NEVER trusts ``source_text`` returned by
an LLM as proof.

Priority verified fields:
  account_number, swift, amount, total, currency, invoice_number, invoice_ref,
  po_number, qty, unit_price.

Rules:
* Must match on the exact cited ``doc_id``, ``doc_version``, and ``page``.
* Must match field context (e.g. ``total`` must not match ``subtotal``;
  ``account_number`` must match bank-account context and exact digit boundaries,
  never phone/invoice numbers).
* Ungrounded or contradictory fields get ``grounded=False, abstained=True`` and
  are quarantined so mandatory verification engines NEVER treat them as PASS/READY.
* Emails may ground proposed commercial facts (``unit_price``, ``qty``, etc.)
  but are strictly forbidden for bank fields (``account_number``, ``swift``).
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from app.documents.extraction.extract import Line, ReadResult
from app.schemas.v2_contracts import GroundedField, TrustLevel

PRIORITY_FIELDS: tuple[str, ...] = (
    "account_number",
    "swift",
    "amount",
    "total",
    "currency",
    "invoice_number",
    "invoice_ref",
    "po_number",
    "bl_number",
)

CRITICAL_FINANCIAL_FIELDS: frozenset[str] = frozenset(
    {"account_number", "swift", "amount", "total", "currency"}
)

BANK_FIELDS: frozenset[str] = frozenset(
    {"account_number", "swift", "bank_name", "beneficiary_name", "iban", "bank_account"}
)

_SUBTOTAL_RE = re.compile(r"\bsub[\s\-]?total\b", re.I)
_TOTAL_CTX_RE = re.compile(r"\b(total|grand\s+total|amount\s+due|net\s+payable|payable\s+sum|invoice\s+total)\b", re.I)
_AMOUNT_CTX_RE = re.compile(r"\b(amount|pay|payable|transfer|remit|sum|total|usd|hkd|eur|gbp|vnd|cny|sgd)\b", re.I)
_ACCOUNT_CTX_RE = re.compile(r"\b(account|acct|a/c|iban|beneficiary|bank|remit|tài\s*khoản|tk)\b", re.I)
_SWIFT_CTX_RE = re.compile(r"\b(swift|bic|bank)\b", re.I)
_INVOICE_CTX_RE = re.compile(r"\b(invoice|inv|bill)\b", re.I)
_PO_CTX_RE = re.compile(r"\b(po|p\.o\.|purchase\s+order)\b", re.I)
_BL_CTX_RE = re.compile(r"\b(b/l|bl|bill\s+of\s+lading)\b", re.I)
_NUMBER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(\d[\d,\s]*(?:\.\d+)?)(?![A-Za-z0-9])")


def _digits_only(s: str) -> str:
    return re.sub(r"\D", "", s)


def _alnum_upper(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", s).upper()


def _to_decimal(val: Any) -> Optional[Decimal]:
    if val is None:
        return None
    s = str(val).strip().replace(",", "").replace(" ", "")
    if not s:
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _line_has_decimal(line_text: str, target: Decimal) -> bool:
    for m in _NUMBER_TOKEN_RE.finditer(line_text):
        cand = _to_decimal(m.group(1))
        if cand is not None and cand == target:
            return True
    return False


def _line_has_exact_digits(line_text: str, target_digits: str) -> bool:
    if not target_digits:
        return False
    # Match digit runs (allowing spaces/hyphens inside an account number) without matching substrings of longer runs
    for m in re.finditer(r"(?<!\d)\d[\d\s\-]{4,}\d(?!\d)", line_text):
        if _digits_only(m.group(0)) == target_digits:
            return True
    return False


def _match_field_on_lines(name: str, value: Any, lines: list[Line]) -> Optional[Line]:
    """Return the first system-read Line on the cited page that verifiably grounds (name, value)."""
    val_str = str(value).strip()
    if not val_str:
        return None

    if name == "account_number":
        target = _digits_only(val_str)
        if len(target) < 6:
            return None
        for ln in lines:
            if _ACCOUNT_CTX_RE.search(ln.text) and _line_has_exact_digits(ln.text, target):
                return ln
        return None

    if name == "swift":
        target = _alnum_upper(val_str)
        if len(target) not in (8, 11):
            return None
        pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(target)}(?![A-Za-z0-9])", re.I)
        for ln in lines:
            if _SWIFT_CTX_RE.search(ln.text) and pat.search(ln.text):
                return ln
        return None

    if name == "total":
        target = _to_decimal(val_str)
        if target is None:
            return None
        for ln in lines:
            if _SUBTOTAL_RE.search(ln.text):
                continue  # NEVER ground `total` from a `subtotal` line
            if _TOTAL_CTX_RE.search(ln.text) and _line_has_decimal(ln.text, target):
                return ln
        return None

    if name == "amount":
        target = _to_decimal(val_str)
        if target is None:
            return None
        for ln in lines:
            if _SUBTOTAL_RE.search(ln.text):
                continue
            if _AMOUNT_CTX_RE.search(ln.text) and _line_has_decimal(ln.text, target):
                return ln
        return None

    if name == "currency":
        curr = val_str.upper()
        if not re.fullmatch(r"[A-Z]{3}", curr):
            return None
        pat = re.compile(rf"\b{re.escape(curr)}\b", re.I)
        for ln in lines:
            if pat.search(ln.text):
                return ln
        return None

    if name in ("invoice_number", "invoice_ref"):
        target = _alnum_upper(val_str)
        for ln in lines:
            if _INVOICE_CTX_RE.search(ln.text) and target in _alnum_upper(ln.text):
                return ln
        return None

    if name == "po_number":
        target = _alnum_upper(val_str)
        for ln in lines:
            if _PO_CTX_RE.search(ln.text) and target in _alnum_upper(ln.text):
                return ln
        return None

    if name == "bl_number":
        target = _alnum_upper(val_str)
        for ln in lines:
            if _BL_CTX_RE.search(ln.text) and target in _alnum_upper(ln.text):
                return ln
        return None

    if name in ("qty", "unit_price"):
        target = _to_decimal(val_str)
        if target is None:
            return None
        for ln in lines:
            if _line_has_decimal(ln.text, target):
                return ln
        return None

    # Generic verbatim substring check for other fields
    low = val_str.lower()
    for ln in lines:
        if low in ln.text.lower():
            return ln
    return None


def verify_field(
    *,
    name: str,
    value: Any,
    raw_read: ReadResult,
    doc_id: str,
    doc_version: int = 1,
    claimed_page: Optional[int] = None,
    claimed_doc_id: Optional[str] = None,
    claimed_doc_version: Optional[int] = None,
    confidence: Optional[float] = None,
) -> GroundedField:
    """Verify one extracted field against system-read ``raw_read`` lines (RULE-039)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return GroundedField(
            name=name,
            value=None,
            doc_id=doc_id,
            doc_version=doc_version,
            page=claimed_page,
            source_text=None,
            confidence=confidence,
            grounded=False,
            abstained=True,
            trust_level=TrustLevel.UNTRUSTED,
        )

    # Reject mismatched doc_id or doc_version claims
    if claimed_doc_id is not None and claimed_doc_id != doc_id:
        return GroundedField(
            name=name,
            value=value,
            doc_id=doc_id,
            doc_version=doc_version,
            page=claimed_page,
            source_text=None,
            confidence=confidence,
            grounded=False,
            abstained=True,
            trust_level=TrustLevel.UNTRUSTED,
        )
    if claimed_doc_version is not None and int(claimed_doc_version) != int(doc_version):
        return GroundedField(
            name=name,
            value=value,
            doc_id=doc_id,
            doc_version=doc_version,
            page=claimed_page,
            source_text=None,
            confidence=confidence,
            grounded=False,
            abstained=True,
            trust_level=TrustLevel.UNTRUSTED,
        )

    # Filter strictly to the cited page when claimed_page is provided
    candidate_lines = (
        [ln for ln in raw_read.lines if ln.page == int(claimed_page)]
        if claimed_page is not None
        else list(raw_read.lines)
    )
    hit = _match_field_on_lines(name, value, candidate_lines)
    if hit is None:
        return GroundedField(
            name=name,
            value=value,
            doc_id=doc_id,
            doc_version=doc_version,
            page=claimed_page,
            source_text=None,
            confidence=confidence,
            grounded=False,
            abstained=True,
            trust_level=TrustLevel.UNTRUSTED,
        )

    return GroundedField(
        name=name,
        value=value,
        doc_id=doc_id,
        doc_version=doc_version,
        page=hit.page,
        source_text=hit.text[:240],
        confidence=confidence if confidence is not None else hit.conf,
        grounded=True,
        abstained=False,
        trust_level=TrustLevel.UNTRUSTED,
    )


def verify_extracted_document(
    extracted: dict[str, Any],
    raw_read: ReadResult,
    *,
    doc_id: Optional[str] = None,
    doc_version: int = 1,
) -> list[GroundedField]:
    """Verify all priority fields and line-item numeric fields of an extracted document."""
    did = doc_id or f"sha:{str(extracted.get('sha256') or 'unknown')[:12]}"
    fields = extracted.get("fields") or {}
    results: list[GroundedField] = []

    for fname in PRIORITY_FIELDS:
        if fname not in fields:
            continue
        entry = fields[fname]
        if isinstance(entry, dict):
            val = entry.get("value")
            src = entry.get("source") if isinstance(entry.get("source"), dict) else {}
            conf = entry.get("confidence")
        else:
            val, src, conf = entry, {}, None

        if val is None:
            continue

        gf = verify_field(
            name=fname,
            value=val,
            raw_read=raw_read,
            doc_id=did,
            doc_version=doc_version,
            claimed_page=src.get("page"),
            claimed_doc_id=src.get("doc_id"),
            claimed_doc_version=src.get("doc_version"),
            confidence=conf,
        )
        results.append(gf)

    # Verify line-item qty, unit_price, and amount strictly against matching SKU/row lines
    for idx, line_item in enumerate(extracted.get("lines") or [], start=1):
        if not isinstance(line_item, dict):
            continue
        sku = str(line_item.get("sku") or "").strip()
        desc = str(line_item.get("description") or "").strip()
        for sub_field in ("qty", "unit_price", "amount"):
            entry = line_item.get(sub_field)
            if not isinstance(entry, dict) or entry.get("value") is None:
                continue
            src = entry.get("source") if isinstance(entry.get("source"), dict) else {}
            claimed_page = src.get("page")
            row_lines = [
                ln for ln in raw_read.lines
                if (claimed_page is None or ln.page == int(claimed_page))
                and (
                    (sku and sku.lower() in ln.text.lower())
                    or (not sku and desc and desc.lower()[:12] in ln.text.lower())
                    or (not sku and not desc)
                )
            ]
            row_read = ReadResult(kind=raw_read.kind, pages=raw_read.pages, lines=row_lines)
            gf = verify_field(
                name="unit_price" if sub_field == "amount" else sub_field,
                value=entry.get("value"),
                raw_read=row_read,
                doc_id=did,
                doc_version=doc_version,
                claimed_page=claimed_page,
                claimed_doc_id=src.get("doc_id"),
                claimed_doc_version=src.get("doc_version"),
                confidence=entry.get("confidence"),
            )
            results.append(
                gf.model_copy(update={"name": f"lines[{idx}].{sub_field}"})
            )

    return results


def enforce_grounding_on_extracted(
    extracted: dict[str, Any],
    grounded_fields: list[GroundedField],
) -> dict[str, Any]:
    """Attach grounding flags and quarantine ungrounded top-level AND line-item values."""
    fields = extracted.get("fields") or {}
    lines = extracted.get("lines") or []
    line_key_re = re.compile(r"^lines\[(\d+)\]\.(qty|unit_price|amount)$")

    for gf in grounded_fields:
        m = line_key_re.match(gf.name)
        if m:
            idx = int(m.group(1)) - 1
            sub_field = m.group(2)
            if 0 <= idx < len(lines) and isinstance(lines[idx], dict) and isinstance(lines[idx].get(sub_field), dict):
                entry = dict(lines[idx][sub_field])
                entry["grounded"] = gf.grounded
                entry["abstained"] = gf.abstained
                if gf.grounded:
                    src = dict(entry.get("source") or {})
                    src["page"] = gf.page
                    src["snippet"] = gf.source_text
                    entry["source"] = src
                else:
                    entry["ungrounded_candidate"] = entry.get("value")
                    entry["value"] = None
                    entry["confidence"] = 0.0
                lines[idx][sub_field] = entry
            continue

        if gf.name not in fields or not isinstance(fields[gf.name], dict):
            continue
        entry = dict(fields[gf.name])
        entry["grounded"] = gf.grounded
        entry["abstained"] = gf.abstained
        if gf.grounded:
            src = dict(entry.get("source") or {})
            src["page"] = gf.page
            src["snippet"] = gf.source_text
            entry["source"] = src
        else:
            # Quarantine ungrounded value so mandatory engines treat it as missing/ABSTAIN
            entry["ungrounded_candidate"] = entry.get("value")
            entry["value"] = None
            entry["confidence"] = 0.0
        fields[gf.name] = entry
    extracted["fields"] = fields
    extracted["lines"] = lines
    return extracted


def verify_email_evidence(
    *,
    field_name: str,
    value: Any,
    email_body: str,
    email_id: str,
) -> GroundedField:
    """Verify commercial fact evidence from an email; strictly forbids bank fields (RULE-039)."""
    if field_name.lower() in BANK_FIELDS:
        return GroundedField(
            name=field_name,
            value=None,
            doc_id=f"email:{email_id}",
            doc_version=1,
            page=1,
            source_text=None,
            confidence=0.0,
            grounded=False,
            abstained=True,
            trust_level=TrustLevel.UNTRUSTED,
        )
    rr = ReadResult(
        kind="email",
        pages=1,
        lines=[Line(text=ln, page=1, conf=1.0) for ln in (email_body or "").splitlines() if ln.strip()],
    )
    return verify_field(
        name=field_name,
        value=value,
        raw_read=rr,
        doc_id=f"email:{email_id}",
        doc_version=1,
        claimed_page=1,
        confidence=1.0,
    )
