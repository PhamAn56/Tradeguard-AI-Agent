"""Read one uploaded .eml file into the email dict the case workspace uses (stdlib only).

The content is untrusted, sender included: an email can support a proposal a person confirms, nothing more.
"""

from __future__ import annotations

import hashlib
import html
import re
from email import message_from_bytes, policy

MAX_EML_BYTES = 2 * 1024 * 1024
MAX_BODY_CHARS = 20_000

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")


def is_eml(filename: str) -> bool:
    return filename.lower().endswith(".eml")


def _extract_part_text(part) -> str:
    try:
        content = part.get_content()
        if isinstance(content, bytes):
            return content.decode("utf-8", errors="replace")
        return str(content)
    except Exception:  # noqa: BLE001 -- unknown charset / malformed transfer encoding fallback
        raw = part.get_payload(decode=True)
        if isinstance(raw, bytes):
            charset = part.get_content_charset() or "utf-8"
            try:
                return raw.decode(charset, errors="replace")
            except LookupError:
                return raw.decode("utf-8", errors="replace")
        return ""


def _strip_html(raw_html: str) -> str:
    no_scripts = _SCRIPT_STYLE_RE.sub(" ", raw_html)
    no_tags = _TAG_RE.sub(" ", no_scripts)
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def parse_eml(data: bytes) -> dict[str, object]:
    """Parse one .eml payload into an untrusted email evidence record.

    Raises ValueError when oversized, malformed, or missing sender/text.
    Attachments are ignored; sender and body are explicitly flagged untrusted.
    """
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("not a readable email (empty payload)")
    if len(data) > MAX_EML_BYTES:
        raise ValueError(f"email larger than {MAX_EML_BYTES // 1024 // 1024} MB")
    try:
        msg = message_from_bytes(bytes(data), policy=policy.default)
        part = msg.get_body(("plain", "html"))
        body = _extract_part_text(part) if part is not None else ""
        if part is not None and part.get_content_type() == "text/html":
            body = _strip_html(body)
        head = {k: str(msg[k] or "").strip() for k in ("from", "to", "date", "subject")}
    except Exception as exc:  # noqa: BLE001 -- malformed headers and unknown charsets raise many types
        raise ValueError(f"not a readable email ({type(exc).__name__})") from exc
    if not head["from"] or not body.strip():
        raise ValueError("not a readable email (no sender or no text)")
    content_sha256 = hashlib.sha256(data).hexdigest()
    # 7 hex digits for short display ID (never long enough to be masked as an account number);
    # full content_sha256 provides collision-resistant identity & snapshot binding.
    return {
        "email_id": f"eml-{content_sha256[:7]}",
        "content_sha256": content_sha256,
        "untrusted": True,
        "sender_trusted": False,
        **head,
        "body": body.strip()[:MAX_BODY_CHARS],
    }
