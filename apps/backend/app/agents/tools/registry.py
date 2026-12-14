"""Tool registry with allowlist, timeout and retry."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutTimeout
from dataclasses import dataclass, field
from typing import Any, Callable


class ToolNotAllowed(Exception):
    pass


class ToolTimeout(Exception):
    pass


class TransientToolError(Exception):
    """Raise from a tool for errors worth retrying (network, rate limit, ...)."""


@dataclass
class Tool:
    name: str
    fn: Callable[..., Any]
    timeout_s: float = 30.0
    retries: int = 2  # extra attempts after the first


@dataclass
class CallRecord:
    tool: str
    attempt: int
    ok: bool
    duration_ms: int
    error: str | None = None


@dataclass
class ToolRegistry:
    allowlist: set[str]
    backoff_s: float = 0.2
    _tools: dict[str, Tool] = field(default_factory=dict)

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def call(self, name: str, *args: Any, records: list[CallRecord] | None = None, **kw: Any) -> Any:
        if name not in self.allowlist:
            raise ToolNotAllowed(f"tool '{name}' is not on the allowlist")
        if name not in self._tools:
            raise ToolNotAllowed(f"tool '{name}' is allowlisted but not registered")
        tool = self._tools[name]
        last: Exception | None = None
        for attempt in range(1, tool.retries + 2):
            t0 = time.monotonic()
            ex = ThreadPoolExecutor(max_workers=1)
            try:
                fut = ex.submit(tool.fn, *args, **kw)
                out = fut.result(timeout=tool.timeout_s)
                self._rec(records, name, attempt, True, t0)
                return out
            except FutTimeout:
                last = ToolTimeout(f"{name} exceeded {tool.timeout_s}s")
                self._rec(records, name, attempt, False, t0, str(last))
            except TransientToolError as err:
                last = err
                self._rec(records, name, attempt, False, t0, f"transient: {err}")
            except Exception as err:  # deterministic failure: do not retry
                self._rec(records, name, attempt, False, t0, f"{type(err).__name__}: {err}")
                raise
            finally:
                ex.shutdown(wait=False, cancel_futures=True)
            if attempt <= tool.retries and self.backoff_s:
                time.sleep(self.backoff_s * 2 ** (attempt - 1))
        assert last is not None
        raise last

    @staticmethod
    def _rec(records, name, attempt, ok, t0, err=None):
        if records is not None:
            records.append(CallRecord(name, attempt, ok, int((time.monotonic() - t0) * 1000), err))
