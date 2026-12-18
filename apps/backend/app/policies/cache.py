"""S4-05 RULE-037: reuse a result only when input hash, rule version and policy version are unchanged.

What is cached is the findings of the mandatory tools (deterministic for one snapshot and one rule
set). The ledger and the Gate are recomputed on every run, so a cache hit can never carry an old
verdict, only old tool output for the very same input. A run in which a tool failed is never cached.

``policy_version`` is supplied by the caller (the Policy Profile of S1/S2 will define it). With no
policy version the key is None and nothing is cached or reused.

In memory only: persistence belongs to the store (S2) and is not done here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple, Optional

from app.policies import ledger as L
from app.schemas.transaction import Finding


class ResultKey(NamedTuple):
    context_hash: str  # binds tenant, transaction and every document / master / lookup value
    catalog_version: str
    policy_version: str


def result_key(context_hash: Optional[str], catalog_version: Optional[str],
               policy_version: Optional[str]) -> Optional[ResultKey]:
    """None unless all three parts are present: an unknown part never matches anything."""
    parts = (context_hash, catalog_version, policy_version)
    if any(p is None or not str(p).strip() for p in parts):
        return None
    return ResultKey(*parts)


@dataclass(frozen=True)
class CachedChecks:
    findings: list[Finding]
    superseded: list[Finding]


def _copy(items: list[Finding]) -> list[Finding]:
    return [f.model_copy(deep=True) for f in items]


class ResultCache:
    def __init__(self) -> None:
        self._items: dict[ResultKey, CachedChecks] = {}

    def __len__(self) -> int:
        return len(self._items)

    def get(self, key: Optional[ResultKey]) -> Optional[CachedChecks]:
        hit = self._items.get(key) if key is not None else None
        return CachedChecks(_copy(hit.findings), _copy(hit.superseded)) if hit else None

    def put(self, key: Optional[ResultKey], findings: list[Finding], superseded: list[Finding]) -> None:
        if key is not None:
            self._items[key] = CachedChecks(_copy(findings), _copy(superseded))


def reuse_ledger(ledger: L.Ledger, cached_key: Optional[ResultKey], current_key: Optional[ResultKey]) -> L.Ledger:
    """The ledger itself if it was produced under the current key, else the same ledger marked STALE."""
    if cached_key is not None and cached_key == current_key:
        return ledger
    return L.mark_stale(ledger, "input, rule version or policy version changed")
