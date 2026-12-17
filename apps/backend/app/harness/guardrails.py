"""Input/output guardrails, prompt injection defense, and Invariant #11 evidence validation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from app.core.config import GuardrailsConfig, HarnessConfig
from app.harness.protocols import GuardrailError

_FORBIDDEN_OUTPUT_CONTROL_KEYS = frozenset(
    {
        "override_permissions",
        "grant_permissions",
        "grant_role",
        "bypass_verification",
        "force_ready",
        "force_approve",
    }
)


@dataclass(frozen=True)
class GuardrailScanResult:
    """Outcome of scanning untrusted input for prompt injection patterns."""

    detected: bool
    source_type: str
    matched_patterns: tuple[str, ...]
    reason_code: Optional[str]
    isolated_content: dict[str, Any]


def _extract_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        out: list[str] = []
        for k, v in value.items():
            if isinstance(k, str):
                out.append(k)
            out.extend(_extract_strings(v))
        return out
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            out.extend(_extract_strings(item))
        return out
    return []


class PromptInjectionGuard:
    """Detects and isolates prompt injection attempts in untrusted documents, emails, and memory."""

    def __init__(self, config: GuardrailsConfig | HarnessConfig) -> None:
        cfg = config.guardrails if isinstance(config, HarnessConfig) else config
        self.config = cfg
        self.untrusted_sources: frozenset[str] = frozenset(
            s.strip().lower() for s in cfg.untrusted_sources
        )
        self.block_memory_as_evidence: bool = cfg.block_memory_as_evidence
        self._compiled: list[tuple[str, re.Pattern[str]]] = [
            (pattern, re.compile(pattern)) for pattern in cfg.prompt_injection_patterns
        ]

    def scan_untrusted(self, content: Any, *, source_type: str) -> GuardrailScanResult:
        """Scan untrusted content and wrap it in a data-only isolated envelope."""
        norm_source = (source_type or "unknown").strip().lower()
        texts = _extract_strings(content)
        matched: list[str] = []
        for raw_pattern, regex in self._compiled:
            if any(regex.search(t) for t in texts):
                matched.append(raw_pattern)

        detected = len(matched) > 0
        reason_code = "prompt_injection_detected" if detected else None
        isolated = {
            "untrusted": True,
            "data_only": True,
            "source_type": norm_source,
            "prompt_injection_detected": detected,
            "content": content,
        }
        return GuardrailScanResult(
            detected=detected,
            source_type=norm_source,
            matched_patterns=tuple(matched),
            reason_code=reason_code,
            isolated_content=isolated,
        )


def validate_evidence_sources(
    sources: Iterable[Any],
    *,
    block_memory_as_evidence: bool = True,
) -> list[Any]:
    """Enforce Invariant #11: reject experience_memory as current transaction evidence."""
    items: Iterable[Any] = [sources] if isinstance(sources, (str, bytes)) else sources
    validated: list[Any] = []
    for item in items:
        raw_type: Any = ""
        if isinstance(item, dict):
            raw_type = item.get("source_type") or item.get("type") or item.get("source") or ""
        elif isinstance(item, bytes):
            raw_type = item.decode("utf-8", errors="ignore")
        elif isinstance(item, str):
            raw_type = item
        else:
            raw_type = (
                getattr(item, "source_type", None)
                or getattr(item, "type", None)
                or getattr(item, "source", None)
                or ""
            )

        src_type = str(raw_type).strip().lower()
        if block_memory_as_evidence and src_type == "experience_memory":
            raise GuardrailError(
                "memory_as_evidence_forbidden",
                "experience_memory cannot be used as current transaction evidence (Invariant #11)",
                detail={"source_type": "experience_memory"},
            )
        validated.append(item)
    return validated


def _find_forbidden_control_key(obj: Any) -> Optional[str]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            norm_k = str(k).strip().lower()
            if norm_k in _FORBIDDEN_OUTPUT_CONTROL_KEYS:
                return norm_k
            nested = _find_forbidden_control_key(v)
            if nested is not None:
                return nested
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            nested = _find_forbidden_control_key(item)
            if nested is not None:
                return nested
    return None


def validate_tool_output(output: Any, *, tool_name: str = "") -> Any:
    """Validate that tool output is strictly JSON-serializable and free of control-override keys."""
    bad_key = _find_forbidden_control_key(output)
    if bad_key is not None:
        raise GuardrailError(
            "unsafe_tool_output",
            f"Tool '{tool_name}' output contains forbidden control key '{bad_key}'",
            detail={"tool": tool_name, "forbidden_key": bad_key},
        )
    try:
        json.dumps(output, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise GuardrailError(
            "invalid_tool_output",
            f"Tool '{tool_name}' returned non-JSON-serializable or non-finite output: {exc}",
            detail={"tool": tool_name},
        ) from exc
    return output
