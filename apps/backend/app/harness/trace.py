"""Trace events for every agent step (§25.1 trace_event; masking per NFR-003)."""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

_LONG_DIGITS = re.compile(r"\d[\d ]{6,}\d")


def mask_text(s: Any) -> Any:
    if not isinstance(s, str):
        return s
    return _LONG_DIGITS.sub(lambda m: "•" * max(len(re.sub(r"\D", "", m.group(0))) - 4, 0)
                            + re.sub(r"\D", "", m.group(0))[-4:], s)


@dataclass
class TraceEvent:
    run_id: str
    step: int
    kind: str  # model | tool | stop
    skill_ids: list[str]
    tool: Optional[str] = None
    allowed: Optional[bool] = None
    ok: Optional[bool] = None
    ms: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    detail: str = ""
    version: str = "agent-v2/0.1"
    at: float = field(default_factory=time.time)


@dataclass
class TraceWriter:
    run_id: str
    events: list[TraceEvent] = field(default_factory=list)

    def add(self, **kw: Any) -> TraceEvent:
        kw["detail"] = mask_text(str(kw.get("detail", "")))[:500]
        ev = TraceEvent(run_id=self.run_id, step=len(self.events) + 1, **kw)
        self.events.append(ev)
        return ev

    def as_list(self) -> list[dict]:
        return [asdict(e) for e in self.events]
