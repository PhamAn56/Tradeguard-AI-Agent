"""S1-04 Tenant-isolated extraction cache (BRD v1.3 §24.3, §25.2).

Keys every cached extraction by:
  (tenant_id, sha256, extractor_version, schema_version, model_id, prompt_version)

Guarantees:
* Strict tenant isolation: identical bytes uploaded by two tenants never share a cache entry.
* No raw bank account numbers, document contents, or credentials are logged.
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from dataclasses import dataclass
from typing import Any, Optional

EXTRACTOR_VERSION = "2.0.0"
EXTRACTION_SCHEMA_VERSION = "2.0.0"
GROUNDING_POLICY_VERSION = "1.0.0"


@dataclass(frozen=True)
class ExtractionCacheKey:
    tenant_id: str
    sha256: str
    extractor_version: str = EXTRACTOR_VERSION
    schema_version: str = EXTRACTION_SCHEMA_VERSION
    model_id: str = "deterministic"
    prompt_version: str = "none"
    grounding_policy_version: str = GROUNDING_POLICY_VERSION
    min_confidence: float = 0.85
    enable_vision: bool = True

    def digest(self) -> str:
        payload = json.dumps(
            [
                self.tenant_id.strip(),
                self.sha256.strip().lower(),
                self.extractor_version,
                self.schema_version,
                self.model_id,
                self.prompt_version,
                self.grounding_policy_version,
                round(float(self.min_confidence), 3),
                bool(self.enable_vision),
            ],
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()


class ExtractionCache:
    """Thread-safe, tenant-isolated in-memory extraction cache with hit/miss metrics."""

    def __init__(self, max_entries: int = 512) -> None:
        self._lock = threading.RLock()
        self._max_entries = max_entries
        self._store: dict[str, dict[str, Any]] = {}
        self._hits = 0
        self._misses = 0

    def get(self, key: ExtractionCacheKey) -> Optional[dict[str, Any]]:
        digest = key.digest()
        with self._lock:
            val = self._store.get(digest)
            if val is None:
                self._misses += 1
                return None
            self._hits += 1
            return copy.deepcopy(val)

    def put(self, key: ExtractionCacheKey, value: dict[str, Any]) -> None:
        digest = key.digest()
        with self._lock:
            if len(self._store) >= self._max_entries and digest not in self._store:
                oldest = next(iter(self._store))
                self._store.pop(oldest, None)
            self._store[digest] = copy.deepcopy(value)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total = self._hits + self._misses
            return {
                "entries": len(self._store),
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": round(self._hits / total, 4) if total else 0.0,
            }
