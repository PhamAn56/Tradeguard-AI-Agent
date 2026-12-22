"""Unified redaction helpers for API responses, HTML reports, and Harness audit logs."""

from __future__ import annotations

import re
from typing import Any

_ACCOUNT_FIELDS = frozenset(
    {
        "account_number",
        "new_account_number",
        "old_account_number",
        "iban",
        "bank_account",
        "beneficiary_account",
        "beneficiary_iban",
        "account_no",
        "bank_account_number",
    }
)

_SECRET_EXACT_FIELDS = frozenset(
    {
        "token",
        "secret",
        "password",
        "passwd",
        "authorization",
        "x_auth_token",
        "x-auth-token",
        "api_key",
        "apikey",
        "access_token",
        "refresh_token",
        "private_key",
        "client_secret",
        "bearer_token",
        "cookie",
    }
)

_SECRET_KEY_SUBSTRINGS = (
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "auth_token",
    "access_token",
    "refresh_token",
    "private_key",
)

_SKIP_TEXT_REDACT_KEYS = frozenset(
    {
        "context_hash",
        "sha256",
        "file_sha256",
        "run_id",
        "mem_id",
        "session_id",
        "transaction_id",
        "tenant_id",
    }
)

_ALREADY_MASKED_RE = re.compile(r"^\*{4}[0-9A-Za-z]{0,4}$")

# Secret patterns in free text
_BEARER_RE = re.compile(r"(?i)\b(Bearer)\s+(?!\[REDACTED\])[^\s'\",;}\]]+")
_KV_SECRET_RE = re.compile(
    r"(?i)\b((?:[a-z0-9_-]*_)?(?:api[_-]?key|apikey|token|secret|password|passwd)|x[-_]auth[-_]token|authorization)"
    r"(\s*[:=]\s*)(?!\[REDACTED\])(['\"]?)([^\s'\",;}\]]+)\3"
)
_KNOWN_KEY_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{16}|tg_live_[A-Za-z0-9_-]{8,})\b"
)

# IBAN & bank account patterns in free text
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:[\s-]?[A-Z0-9]{2,4}){2,8}\b")
_CTX_ACCOUNT_RE = re.compile(
    r"(?i)(\b(?:account(?:\s*(?:no\.?|number|#))?|acct\.?|bank\s*account)\s*[:#=-]?\s*)"
    r"([0-9][0-9\s-]{6,24}[0-9])"
)
_GROUPED_DIGITS_RE = re.compile(r"\b\d{3,4}(?:[-\s]\d{3,4}){2,4}\b")
_LONG_DIGITS_RE = re.compile(r"\b\d{10,22}\b")


def mask_account(value: Any) -> Any:
    """Mask a bank account number or IBAN, retaining at most the last 4 alphanumeric chars (idempotent)."""
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped == "":
            return value
        if _ALREADY_MASKED_RE.match(stripped):
            return stripped
    cleaned = re.sub(r"[^0-9A-Za-z]", "", str(value))
    if not cleaned:
        return value
    if len(cleaned) <= 4:
        return "****"
    return f"****{cleaned[-4:]}"


def _is_secret_key(key: str) -> bool:
    norm = key.strip().lower().replace("-", "_")
    if norm in _SECRET_EXACT_FIELDS or key.strip().lower() in _SECRET_EXACT_FIELDS:
        return True
    return any(sub in norm for sub in _SECRET_KEY_SUBSTRINGS)


def _is_account_key(key: str) -> bool:
    return key.strip().lower().replace("-", "_") in _ACCOUNT_FIELDS


def _mask_iban_match(match: re.Match[str]) -> str:
    raw = match.group(0)
    alnum = re.sub(r"[^0-9A-Za-z]", "", raw)
    if len(alnum) < 12 or len(alnum) > 34:
        return raw
    return mask_account(alnum)


def _mask_grouped_digits(match: re.Match[str]) -> str:
    raw = match.group(0)
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 10:
        return raw
    return mask_account(digits)


def redact_text(text: str) -> str:
    """Redact IBANs, bank account numbers, and API keys/tokens/secrets in free text."""
    if not isinstance(text, str) or not text:
        return text

    out = _BEARER_RE.sub(r"\1 [REDACTED]", text)
    out = _KNOWN_KEY_RE.sub("[REDACTED]", out)

    def _kv_replace(m: re.Match[str]) -> str:
        val = m.group(4)
        if val == "[REDACTED]":
            return m.group(0)
        if m.group(1).lower() == "authorization" and val.lower() == "bearer":
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}[REDACTED]"

    out = _KV_SECRET_RE.sub(_kv_replace, out)
    out = _IBAN_RE.sub(_mask_iban_match, out)
    out = _CTX_ACCOUNT_RE.sub(lambda m: f"{m.group(1)}{mask_account(m.group(2))}", out)
    out = _GROUPED_DIGITS_RE.sub(_mask_grouped_digits, out)
    out = _LONG_DIGITS_RE.sub(lambda m: mask_account(m.group(0)), out)
    return out


def redact_obj(obj: Any) -> Any:
    """Recursively redact sensitive keys and free-text values in dicts/lists."""
    if isinstance(obj, dict):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            key_str = str(k)
            if _is_secret_key(key_str):
                out[k] = None if v is None else "[REDACTED]"
            elif _is_account_key(key_str):
                if isinstance(v, dict) and "value" in v:
                    masked_dict = {
                        dk: (mask_account(dv) if dk == "value" else redact_obj(dv))
                        for dk, dv in v.items()
                    }
                    out[k] = masked_dict
                elif isinstance(v, list):
                    out[k] = [mask_account(x) for x in v]
                else:
                    out[k] = mask_account(v)
            elif key_str.lower() in _SKIP_TEXT_REDACT_KEYS:
                out[k] = v
            else:
                out[k] = redact_obj(v)
        return out
    if isinstance(obj, list):
        return [redact_obj(x) for x in obj]
    if isinstance(obj, tuple):
        return tuple(redact_obj(x) for x in obj)
    if isinstance(obj, str):
        return redact_text(obj)
    return obj
