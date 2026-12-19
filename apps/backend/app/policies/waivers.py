"""S2 waivers -> S4 ledger, by canonical Rule ID and finding scope (RULE-031, invariant 6).

S2 (``services/review.py``) decides WHO may waive, until WHEN and for which snapshot, and stores one
waiver per finding: ``finding_key = "<rule id>|<subject>"`` with the V1 rule id of the finding
(``DOC-011``...). S4 decides WHAT can be waived: only catalog rules whose closure has W, never at
Critical level, and never a subject that is not open. This module is the one place that joins the two:

* the rule id is mapped to the canonical ``RULE-xxx`` (a V1 code or a canonical id are both accepted);
* a waiver covers exactly the subject in its ``finding_key``. Confirming one subject never waives the
  whole rule; the rule becomes WAIVED only when every open subject has an active waiver;
* a waiver that cannot be applied (unknown or non-waivable rule, subject not open, Critical, another
  snapshot, finding_key and rule_id that disagree) is REJECTED with a reason and changes nothing, so
  the result stays open: READY is never reached through a waiver the ledger did not accept.

Pure functions, no LLM, no I/O. Expiry and role checks stay with S2: pass only the waivers that
``review.active_waivers`` still holds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Union

from app.harness.stop_reasons import StopReason
from app.policies import catalog
from app.policies.gate import GateResult, gate
from app.policies.ledger import Ledger, WaiverNotAllowedError, waive


@dataclass(frozen=True)
class WaiverRef:
    rule_id: str      # canonical RULE-xxx
    subject: str      # "" = a finding without a subject
    waiver_id: str    # stable id for the audit trail: "<run_id>:<seq>" unless the record has its own


def canonical_rule_id(code: Any) -> Optional[str]:
    """V1 code or canonical id -> canonical RULE-xxx; None if the catalog does not know it."""
    if not isinstance(code, str):
        return None
    rid = catalog.V1_TO_RULE.get(code.strip(), code.strip())
    return rid if rid in catalog.RULES else None


def waiver_refs(records: Iterable[Mapping[str, Any]], *, context_hash: Optional[str] = None
                ) -> tuple[list[WaiverRef], list[str]]:
    """S2 waiver rows -> refs, plus the reasons of the rows that cannot be used."""
    refs: list[WaiverRef] = []
    rejected: list[str] = []
    for rec in records:
        key = rec.get("finding_key") if isinstance(rec, Mapping) else None
        if not isinstance(key, str) or "|" not in key:
            rejected.append(f"waiver without a usable finding_key: {key!r}")
            continue
        rule_part, subject = key.split("|", 1)
        canon, declared = canonical_rule_id(rule_part), canonical_rule_id(rec.get("rule_id"))
        if canon is None or declared is None:
            rejected.append(f"{key}: unknown rule")
            continue
        if canon != declared:
            rejected.append(f"{key}: finding_key and rule_id disagree ({canon} vs {declared})")
            continue
        if context_hash is not None and rec.get("context_hash") != context_hash:
            rejected.append(f"{key}: the waiver belongs to another snapshot")
            continue
        wid = rec.get("waiver_id") or (f"{rec['run_id']}:{rec['seq']}" if "run_id" in rec and "seq" in rec else None)
        if not isinstance(wid, str) or not wid.strip():
            rejected.append(f"{key}: waiver has no id")
            continue
        refs.append(WaiverRef(canon, subject, wid))
    return refs, rejected


def apply_waivers(ledger: Ledger, records: Iterable[Mapping[str, Any]], *, check_snapshot: bool = True
                  ) -> tuple[Ledger, list[str]]:
    """Apply the usable waivers to ``ledger``; returns (ledger, rejected reasons)."""
    refs, rejected = waiver_refs(records, context_hash=ledger.context_hash if check_snapshot else None)
    for ref in refs:
        try:
            ledger = waive(ledger, ref.rule_id, ref.waiver_id, subject=ref.subject)
        except (WaiverNotAllowedError, StopIteration, KeyError) as exc:
            rejected.append(f"{ref.rule_id}|{ref.subject}: {exc}")
    return ledger, rejected


def regate(ledger: Union[Ledger, Mapping[str, Any]], records: Iterable[Mapping[str, Any]],
           stop_reason: Union[StopReason, str, None] = None) -> tuple[Ledger, GateResult, list[str]]:
    """Waivers on a ledger (or its dict from ``PolicyGateRunner.verify``), then the Gate again."""
    base = ledger if isinstance(ledger, Ledger) else Ledger.model_validate(ledger)
    waived, rejected = apply_waivers(base, records)
    return waived, gate(waived, stop_reason), rejected
