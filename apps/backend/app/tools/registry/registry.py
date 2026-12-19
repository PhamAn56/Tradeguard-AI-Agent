"""V2 Tool Registry (S3, reviewed by S2/S4).

One place that knows every tool the Agent may ever call. A Skill only *selects*
from this registry (its allowlist); the registry validates arguments, runs the
handler and reports a typed result. Tools that would act outside TradeGuard --
pay, send, approve, edit master data or rules -- do not exist here and cannot
be registered (FORBIDDEN_TOOL_NAMES).

`app/agents/tools/registry.py` stays the V1 workflow registry.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

FORBIDDEN_TOOL_NAMES = frozenset({
    "transfer_funds", "pay", "release_payment", "approve_payment", "approve", "waive", "grant_waiver",
    "send_email", "send_message", "update_master", "update_vendor_master", "write_master",
    "update_rule", "edit_policy", "approve_po_revision",
})

Kind = Literal["read", "control"]


class ToolDenied(Exception):
    """The call is not allowed (unknown tool, not on the skill allowlist, or a policy refusal)."""


class ToolArgError(Exception):
    """The arguments do not match the tool's schema."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict
    kind: Kind
    handler: Callable[..., Any]
    retry_safe: bool = False  # only read tools may be retried

    def as_model_tool(self) -> dict:
        """Shape used by tool-use model APIs (name / description / input_schema)."""
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


@dataclass
class ToolResult:
    ok: bool
    output: Any = None
    error: str | None = None
    denied: bool = False
    ms: int = 0
    progress_key: str | None = None  # same key twice = no new information


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def _validate(schema: dict, args: Any) -> None:
    if not isinstance(args, dict):
        raise ToolArgError("arguments must be an object")
    props = schema.get("properties", {})
    for req in schema.get("required", []):
        if req not in args or args[req] in (None, ""):
            raise ToolArgError(f"missing required argument '{req}'")
    for k, v in args.items():
        if k not in props:
            raise ToolArgError(f"unknown argument '{k}'")
        t = props[k].get("type")
        if t and not isinstance(v, _TYPES[t]):
            raise ToolArgError(f"argument '{k}' must be {t}")
        if "enum" in props[k] and v not in props[k]["enum"]:
            raise ToolArgError(f"argument '{k}' must be one of {props[k]['enum']}")
        if t == "string" and len(v) > props[k].get("maxLength", 4000):
            raise ToolArgError(f"argument '{k}' is too long")


@dataclass
class ToolRegistry:
    tools: dict[str, ToolSpec] = field(default_factory=dict)

    def register(self, spec: ToolSpec) -> None:
        if spec.name in FORBIDDEN_TOOL_NAMES:
            raise ValueError(f"'{spec.name}' acts outside TradeGuard and can never be a tool")
        if spec.name in self.tools:
            raise ValueError(f"tool '{spec.name}' already registered")
        if spec.retry_safe and spec.kind != "read":
            raise ValueError("only read tools may be marked retry_safe")
        self.tools[spec.name] = spec

    def names(self) -> set[str]:
        return set(self.tools)

    def specs_for(self, allowlist: set[str] | list[str]) -> list[ToolSpec]:
        """The tools a model may *see*: only those on the allowlist, in a stable order."""
        return [self.tools[n] for n in sorted(set(allowlist)) if n in self.tools]

    def execute(self, name: str, args: dict, allowlist: set[str], ctx: Any) -> ToolResult:
        t0 = time.perf_counter()
        if name in FORBIDDEN_TOOL_NAMES or name not in self.tools:
            return ToolResult(False, error=f"tool '{name}' does not exist", denied=True)
        if name not in allowlist:
            return ToolResult(False, error=f"tool '{name}' is not allowed for the active skills", denied=True)
        spec = self.tools[name]
        try:
            _validate(spec.input_schema, args)
            out = spec.handler(ctx, **args)
        except ToolArgError as e:
            return ToolResult(False, error=f"bad arguments: {e}", ms=_ms(t0))
        except ToolDenied as e:
            return ToolResult(False, error=f"denied by policy: {e}", denied=True, ms=_ms(t0))
        except Exception as e:  # noqa: BLE001 -- reported to the model as a tool error, never raised
            return ToolResult(False, error=f"{type(e).__name__}", ms=_ms(t0))
        key = None
        if spec.kind == "read":
            key = f"{name}:{sorted(args.items())}"
        return ToolResult(True, output=out, ms=_ms(t0), progress_key=key)


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)
