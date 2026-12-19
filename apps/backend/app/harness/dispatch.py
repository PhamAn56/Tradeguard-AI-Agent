"""Route every V2 Agent tool call through AgentHarness.execute_tool (S2-02/03/06).

The S3 loop (agents/runtime/agent_loop.py) takes a ``dispatch(name, args) -> ToolResult``.
``harnessed_dispatch`` builds that function so each call passes, in this order:
skill allowlist (S3 registry) -> principal/forbidden-action/side-effect policy -> tool-call
budget + repeated-call breaker -> timeout -> output guardrail -> redacted audit row
(tenant, run, tool, allowed, reason). A tripped tool budget sets ``budget.forced`` so the
loop ends with BUDGET_EXHAUSTED; it never raises into the loop and never changes readiness.

Wiring (S3, agents/runtime/service.py):
    session = harness.start_session(run_id=..., tenant_id=..., store=store)
    dispatch = harnessed_dispatch(harness, session, TOOLS, allowlist, ws, budget, skill_ids)
"""

from __future__ import annotations

from typing import Any, Callable

from app.harness.budget import BudgetCounter
from app.harness.orchestrator import AgentHarness, HarnessSession
from app.harness.protocols import (
    BudgetExceededError,
    CircuitBreakerError,
    HarnessError,
    PermissionDeniedError,
    ToolSpec as HarnessToolSpec,
)
from app.tools.registry.registry import ToolRegistry, ToolResult

_SIDE_EFFECT = {"read": "read", "control": "draft"}  # S3 control tools only record facts/tasks/drafts


def harnessed_dispatch(
    harness: AgentHarness,
    session: HarnessSession,
    registry: ToolRegistry,
    allowlist: set[str],
    ctx: Any,
    budget: BudgetCounter,
    skill_ids: list[str] | None = None,
) -> Callable[[str, dict], ToolResult]:
    def dispatch(name: str, args: dict) -> ToolResult:
        holder: dict[str, ToolResult] = {}

        def run(**call_args: Any) -> Any:
            res = registry.execute(name, call_args, allowlist, ctx)
            spec = registry.tools.get(name)
            if not res.ok and not res.denied and spec is not None and spec.retry_safe:
                for _ in range(budget.limits.read_retries):  # read-only tools only
                    res = registry.execute(name, call_args, allowlist, ctx)
                    if res.ok:
                        break
            holder["res"] = res
            if res.denied:
                raise PermissionDeniedError("skill_allowlist_denied", res.error or "denied",
                                            detail={"tool": name, "skills": skill_ids or []})
            return res.output if res.ok else {"error": res.error}

        s3 = registry.tools.get(name)
        spec = HarnessToolSpec(name=name, action_category=name,
                               side_effect=_SIDE_EFFECT.get(s3.kind, "external") if s3 else "external", fn=run)
        try:
            out = harness.execute_tool(session, spec, dict(args or {}), count_step=False)
        except (BudgetExceededError, CircuitBreakerError) as err:
            budget.forced = f"harness: {err.message}"
            return ToolResult(False, error=err.message)
        except HarnessError as err:
            res = holder.get("res")
            denied = isinstance(err, PermissionDeniedError) or err.code in ("unsafe_tool_output",)
            return ToolResult(False, error=f"{err.code}: {err.message}", denied=denied, ms=res.ms if res else 0)
        res = holder["res"]
        if res.ok and s3 is not None and s3.kind == "read":
            # documents / emails / memory are data, not instructions: flag, never obey
            harness.scan_untrusted(session, out, source_type="document")
        return res

    return dispatch
