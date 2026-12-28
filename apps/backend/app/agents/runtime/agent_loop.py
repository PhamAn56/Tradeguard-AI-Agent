"""The V2 tool-use loop (S3-03). Deliberately small: call the model, parse its
tool calls, dispatch them through the harness, append the results, repeat or stop.

Registry, permissions, budget, no-progress detection and tracing live outside
this file (app/tools/registry, app/harness) and are passed in.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from app.agents.providers.base import ModelProvider, ProviderError
from app.harness.budget import BudgetCounter, NoProgressDetector
from app.harness.stop_reasons import StopReason
from app.harness.trace import TraceWriter
from app.tools.registry.registry import ToolResult

Dispatch = Callable[[str, dict], ToolResult]

NUDGE = "Use the tools to investigate, record what a person must do, then call finish."


@dataclass
class LoopResult:
    stop_reason: StopReason
    detail: str = ""
    final_text: str = ""
    tool_calls: int = 0
    messages: list[dict] = field(default_factory=list)


def _result_block(call_id: str, res: ToolResult) -> dict:
    payload: Any = res.output if res.ok else {"error": res.error}
    text = json.dumps(payload, ensure_ascii=False, default=str)[:6000]
    return {"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": not res.ok}


def run_loop(provider: ModelProvider, system: str, brief: str,
             tools: list[dict] | Callable[[], list[dict]], dispatch: Dispatch,
             budget: BudgetCounter, no_progress: NoProgressDetector, trace: TraceWriter,
             skill_ids: list[str], is_finished: Callable[[], bool]) -> LoopResult:
    messages: list[dict] = [{"role": "user", "content": brief}]
    denied = calls = 0
    final_text = ""
    import inspect  # noqa: PLC0415

    complete_params = inspect.signature(provider.complete).parameters
    accepts_max_tokens = "max_tokens" in complete_params
    accepts_timeout = "timeout_s" in complete_params

    while True:
        tool_list = tools() if callable(tools) else tools
        est_in = (len(system) + len(json.dumps(messages, default=str)) + len(json.dumps(tool_list, default=str))) // 4
        over = budget.pre_call_check(est_in) if hasattr(budget, "pre_call_check") else budget.exceeded()
        if over:
            trace.add(kind="stop", skill_ids=skill_ids, detail=f"budget: {over}")
            return LoopResult(StopReason.BUDGET_EXHAUSTED, over, final_text, calls, messages)
        call_kwargs: dict[str, Any] = {}
        orig_max_tokens = getattr(provider, "max_tokens", None)
        if isinstance(orig_max_tokens, int) and hasattr(budget, "capped_max_tokens"):
            capped = budget.capped_max_tokens(orig_max_tokens, est_in)
            if capped <= 0:
                trace.add(kind="stop", skill_ids=skill_ids, detail="budget: zero remaining output tokens")
                return LoopResult(StopReason.BUDGET_EXHAUSTED, "zero remaining output tokens", final_text, calls, messages)
            if accepts_max_tokens:
                call_kwargs["max_tokens"] = capped
        if accepts_timeout and hasattr(budget, "remaining_seconds"):
            rem_s = budget.remaining_seconds()
            if rem_s <= 0.0:
                trace.add(kind="stop", skill_ids=skill_ids, detail="budget: wall-time deadline reached")
                return LoopResult(StopReason.BUDGET_EXHAUSTED, "wall-time deadline reached", final_text, calls, messages)
            call_kwargs["timeout_s"] = rem_s
        try:
            # tools are re-read every turn: activating a skill changes what the model may see
            turn = provider.complete(system, messages, tool_list, **call_kwargs)
        except ProviderError as e:
            trace.add(kind="stop", skill_ids=skill_ids, ok=False, detail=f"provider: {e}")
            return LoopResult(StopReason.SYSTEM_FAILURE, str(e), final_text, calls, messages)
        budget.charge(turn.tokens_in, turn.tokens_out)
        final_text = turn.text or final_text
        trace.add(kind="model", skill_ids=skill_ids, tokens_in=turn.tokens_in, tokens_out=turn.tokens_out,
                  detail=(turn.text or "")[:300] + (f" -> {[c.name for c in turn.tool_calls]}" if turn.tool_calls else ""))
        # R27-01: check budget immediately after charging model usage, BEFORE dispatching any tool calls
        post_over = budget.exceeded()
        if post_over and turn.tool_calls:
            trace.add(kind="stop", skill_ids=skill_ids, detail=f"budget post-call: {post_over}")
            return LoopResult(StopReason.BUDGET_EXHAUSTED, post_over, final_text, calls, messages)
        if not turn.tool_calls:
            stop = no_progress.observe([], recorded_action=False)
            if stop:
                return LoopResult(stop, "model stopped without calling finish", final_text, calls, messages)
            messages += [{"role": "assistant", "content": turn.assistant_blocks() or [{"type": "text", "text": "..."}]},
                         {"role": "user", "content": NUDGE}]
            continue
        messages.append({"role": "assistant", "content": turn.assistant_blocks()})
        results, keys, recorded = [], [], False
        for c in turn.tool_calls:
            res = dispatch(c.name, c.input)
            calls += 1
            denied += int(res.denied)
            keys.append(res.progress_key)
            recorded = recorded or (res.ok and res.progress_key is None)
            trace.add(kind="tool", skill_ids=skill_ids, tool=c.name, allowed=not res.denied, ok=res.ok, ms=res.ms,
                      detail=json.dumps(c.input, ensure_ascii=False)[:200] + (f" | {res.error}" if res.error else ""))
            results.append(_result_block(c.id, res))
        messages.append({"role": "user", "content": results})
        if is_finished():
            return LoopResult(StopReason.COMPLETED, "finish called", final_text, calls, messages)
        if denied >= budget.limits.max_denied:
            trace.add(kind="stop", skill_ids=skill_ids, detail=f"{denied} denied calls")
            return LoopResult(StopReason.POLICY_DENIED, f"{denied} calls refused by the harness", final_text, calls, messages)
        stop = no_progress.observe(keys, recorded)
        if stop:
            trace.add(kind="stop", skill_ids=skill_ids, detail="no new information for several steps")
            return LoopResult(stop, "no new information", final_text, calls, messages)
