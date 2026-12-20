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

import time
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
    budget.ledger = session.budget
    budget.limits.max_steps = min(budget.limits.max_steps, session.budget.config.max_steps)
    budget.limits.max_seconds = min(budget.limits.max_seconds, session.budget.config.max_wall_time_sec)

    def attempt(name: str, args: dict) -> ToolResult:
        holder: dict[str, ToolResult] = {}

        def run(**call_args: Any) -> Any:
            execution = getattr(ctx, "exec_ctx", None)
            if ({"tenant_id", "run_id"} & call_args.keys() or
                    execution and (execution.tenant_id != session.audit.tenant_id or execution.run_id != session.run_id)):
                raise PermissionDeniedError("scope_denied", "Tool scope must match the harness session")
            res = registry.execute(name, call_args, allowlist, ctx)
            holder["res"] = res
            if res.denied or (res.error or "").startswith("bad arguments:"):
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

    def dispatch(name: str, args: dict) -> ToolResult:
        tool = registry.tools.get(name)
        retries = max(0, budget.limits.read_retries) if tool and tool.kind == "read" and tool.retry_safe else 0
        for _ in range(retries + 1):
            if budget.forced or time.monotonic() - budget.started >= budget.limits.max_seconds:
                budget.forced = budget.forced or "time budget exhausted"
                return ToolResult(False, error=budget.forced)
            result = attempt(name, args)
            if result.ok or result.denied or budget.forced or result.error and "timeout" in result.error.lower():
                return result
        return result

    return dispatch
