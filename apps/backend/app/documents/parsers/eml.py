"""Read one uploaded .eml file into the email dict the case workspace uses (stdlib only).

The content is untrusted, sender included: an email can support a proposal a person confirms, nothing more."""

from __future__ import annotations

import hashlib
import re
from email import message_from_bytes, policy

MAX_EML_BYTES = 2 * 1024 * 1024
MAX_BODY_CHARS = 20_000


def is_eml(filename: str) -> bool:
    return filename.lower().endswith(".eml")


def parse_eml(data: bytes) -> dict[str, str]:
    """Raises ValueError when the file has no sender or no readable text. Attachments are ignored."""
    try:
        msg = message_from_bytes(data, policy=policy.default)
        part = msg.get_body(("plain", "html"))
        body = part.get_content() if part is not None else ""
        if part is not None and part.get_content_type() == "text/html":
            body = re.sub(r"<[^>]+>", " ", body)
        head = {k: str(msg[k] or "").strip() for k in ("from", "to", "date", "subject")}
    except Exception as exc:  # noqa: BLE001 -- malformed headers and unknown charsets raise many types
        raise ValueError(f"not a readable email ({type(exc).__name__})") from exc
    if not head["from"] or not body.strip():
        raise ValueError("not a readable email (no sender or no text)")
    # 7 hex digits: never long enough to be masked as an account number
    return {"email_id": f"eml-{hashlib.sha256(data).hexdigest()[:7]}", **head, "body": body.strip()[:MAX_BODY_CHARS]}
