"""Structured, automatically redacted audit logger for Agent Harness sessions."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.core.redaction import redact_obj


class HarnessAuditLogger:
    """Records structured Harness events per session and redacts all sensitive fields."""

    def __init__(
        self,
        *,
        session_id: Optional[str] = None,
        run_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
        store: Any = None,
    ) -> None:
        self.session_id: str = session_id or f"hs-{uuid.uuid4().hex[:12]}"
        self.run_id: Optional[str] = run_id
        self.tenant_id: Optional[str] = tenant_id
        self._store = store
        self._events: list[dict[str, Any]] = []

    def record(
        self,
        *,
        event_type: str,
        principal_type: str = "agent",
        role: Optional[str] = None,
        actor_id: str = "agent",
        tool_name: Optional[str] = None,
        allowed: bool = True,
        reason_code: Optional[str] = None,
        duration_ms: int = 0,
        detail: Optional[dict[str, Any]] = None,
        run_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create, redact, buffer, and optionally persist a structured audit event."""
        effective_run_id = run_id if run_id is not None else self.run_id
        effective_tenant_id = tenant_id if tenant_id is not None else self.tenant_id
        raw_event: dict[str, Any] = {
            "session_id": self.session_id,
            "run_id": effective_run_id,
            "principal_type": principal_type,
            "role": role,
            "actor_id": actor_id,
            "event_type": event_type,
            "tool_name": tool_name,
            "allowed": bool(allowed),
            "reason_code": reason_code,
            "duration_ms": int(duration_ms),
            "detail": detail or {},
            "at": datetime.now(timezone.utc).isoformat(),
        }
        redacted_event: dict[str, Any] = redact_obj(raw_event)
        self._events.append(redacted_event)

        if (
            self._store is not None
            and effective_run_id
            and hasattr(self._store, "add_harness_audit")
        ):
            if effective_tenant_id is not None:
                self._store.add_harness_audit(
                    effective_run_id, redacted_event, tenant_id=effective_tenant_id
                )
            else:
                self._store.add_harness_audit(effective_run_id, redacted_event)

        return redacted_event

    @property
    def events(self) -> list[dict[str, Any]]:
        """Return a shallow copy of all redacted audit events recorded in this session."""
        return list(self._events)

    def summary(self) -> dict[str, Any]:
        """Return aggregate telemetry counts for UI and API reporting."""
        blocked = sum(1 for e in self._events if not e.get("allowed", True))
        alerts = sum(
            1
            for e in self._events
            if e.get("event_type") == "guardrail_alert"
            or e.get("reason_code") == "prompt_injection_detected"
        )
        return {
            "session_id": self.session_id,
            "total_events": len(self._events),
            "blocked_calls": blocked,
            "guardrail_alerts": alerts,
        }
