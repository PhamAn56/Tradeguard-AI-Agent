"""Subject names of line-level findings (single source for check tools and the ledger).

The ledger (app/policies) uses these to know which subjects a rule must cover
(BRD 9: OBL-COM is complete only when every line and total has been checked).
Changing a format here changes it for the check tools and the ledger together.
"""

from __future__ import annotations

from app.engines.normalize import norm_code
from app.schemas.transaction import CheckConfig, DocType, LineItem


def line_key(line: LineItem) -> str:
    return norm_code(line.line_id) or norm_code(line.sku) or "?"


def invoice_line(idx: int, line: LineItem) -> str:
    return f"inv line {idx} ({line.sku or line.line_id or '?'})"


def po_line(key: str, line: LineItem) -> str:
    return f"PO line {key} ({line.sku or '?'})"


def packing_line(idx: int, line: LineItem) -> str:
    return f"PL line {idx} ({line.sku or line.line_id or '?'})"


def required_documents(cfg: CheckConfig) -> list[DocType]:
    required = list(dict.fromkeys(cfg.required_documents))
    if cfg.co_required and DocType.CERT_OF_ORIGIN not in required:
        required.append(DocType.CERT_OF_ORIGIN)
    return required
