"""Evaluate one run with the V2 agent (or the V1.75 baseline) -- POST /evaluate.

    gate (deterministic) == READY  -> the agent does not start
    otherwise                      -> load skills for the open obligations,
                                      run the tool-use loop under the harness,
                                      record facts / tasks / drafts / trace

The gate after the run is the gate before it: nothing the agent records can
make a payment READY. If no model is configured, the V1.75 scheduler runs on
the same tools and the result says so.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

from app.agents.providers import anthropic_provider
from app.agents.providers.base import ModelProvider, ProviderError
from app.agents.providers.rule_scheduler import RuleSchedulerProvider
from app.agents.runtime.agent_loop import run_loop
from app.agents.runtime.gate_bridge import gate_of, obligations_view, open_obligations
from app.harness.budget import BudgetCounter, Limits, NoProgressDetector
from app.harness.stop_reasons import ABNORMAL, StopReason
from app.harness.trace import TraceWriter
from app.skills.registry.loader import active_skills
from app.tools.registry.case_tools import build_registry, build_workspace, mask
from app.tools.registry.registry import ToolResult

PROMPT = (Path(__file__).resolve().parents[1] / "prompts" / "system.md").read_text(encoding="utf-8")
TOOLS = build_registry()


def _system(skills) -> str:
    parts = [PROMPT, "\nActive skills for this case:"]
    for s in skills:
        parts.append(f"\n## {s.skill_id} {s.name}\n{s.instructions}")
    return "\n".join(parts)


def _brief(state: dict, view: dict, skills) -> str:
    lines = [f"Transaction {state.get('transaction_id')} (run {state.get('run_id')}). Gate: {view['gate']}.",
             "Open obligations:"]
    for k, o in view["obligations"].items():
        if o["status"] == "PASSED":
            continue
        lines.append(f"- {k} {o['status']}: " + "; ".join(f"{f['rule_id']} {f.get('subject') or ''} {f['message']}"
                                                         for f in o["open"][:6]))
    lines.append(f"Skills loaded: {', '.join(s.skill_id for s in skills)}. Start with read_ledger.")
    return mask("\n".join(lines))


def _dispatcher(ws, allowlist: set[str], limits: Limits):
    def dispatch(name: str, args: dict) -> ToolResult:
        res = TOOLS.execute(name, args, allowlist, ws)
        spec = TOOLS.tools.get(name)
        if not res.ok and not res.denied and spec and spec.retry_safe:
            for _ in range(limits.read_retries):  # one retry, read-only tools only
                res = TOOLS.execute(name, args, allowlist, ws)
                if res.ok:
                    break
        return res
    return dispatch


def pick_provider(variant: str, ws, provider: Optional[ModelProvider]) -> tuple[Any, str, Optional[str]]:
    if variant == "v1_75":
        return RuleSchedulerProvider(ws), "v1_75", None
    if provider is not None:
        return provider, "v2", None
    if anthropic_provider.available():
        try:
            return anthropic_provider.AnthropicProvider(), "v2", None
        except ProviderError as e:
            note = str(e)
    else:
        note = "no LLM configured (set ANTHROPIC_API_KEY and install the 'agent' extra)"
    return RuleSchedulerProvider(ws), "v1_75", f"fallback to V1.75: {note}"


def evaluate(state: dict, store: Any = None, provider: Optional[ModelProvider] = None, variant: str = "v2",
             limits: Optional[Limits] = None, emails: Optional[list[dict]] = None, save: bool = True) -> dict:
    t0 = time.time()
    gate = gate_of(state)
    view = obligations_view(state)
    result: dict[str, Any] = {"run_id": state.get("run_id"), "gate_before": gate, "gate_after": gate,
                              "requested_variant": variant, "ran": False}
    if gate == "READY":
        result["reason"] = "gate READY: all mandatory obligations passed, the agent is not started"
        return result
    opens = open_obligations(state)
    skills = active_skills(opens)
    allowlist = {t for s in skills for t in s.tools}
    ws = build_workspace(state, store, extra_emails=emails)
    prov, used, note = pick_provider(variant, ws, provider)
    limits = limits or Limits()
    budget, nop = BudgetCounter(limits), NoProgressDetector(limits.max_no_progress)
    trace = TraceWriter(state.get("run_id") or "adhoc")
    skill_ids = [s.skill_id for s in skills]
    trace.add(kind="model", skill_ids=skill_ids, detail=f"skills selected for {opens}: {skill_ids}; tools {sorted(allowlist)}")

    loop = run_loop(prov, _system(skills), _brief(state, view, skills),
                    [s.as_model_tool() for s in TOOLS.specs_for(allowlist)],
                    _dispatcher(ws, allowlist, limits), budget, nop, trace, skill_ids, lambda: ws.finished is not None)

    stop = loop.stop_reason
    if stop == StopReason.COMPLETED and ws.finished:
        stop = {"needs_human": StopReason.WAITING_HUMAN, "waiting_external": StopReason.WAITING_EXTERNAL}.get(
            ws.finished["outcome"], StopReason.COMPLETED)
    fallback = None
    if stop in ABNORMAL or not ws.tasks:
        from app.agents.resolution_agent.resolution import build_resolution  # V1 templates
        fallback = build_resolution(state)["tasks"]
    result.update({
        "ran": True, "variant": used, "provider": getattr(prov, "name", "?"), "model": getattr(prov, "model", "?"),
        "note": note, "skills": skill_ids, "allowlist": sorted(allowlist), "open_obligations": opens,
        "stop_reason": stop.value, "stop_detail": loop.detail, "final_text": mask(loop.final_text)[:2000],
        "facts": ws.facts, "tasks": ws.tasks, "drafts": ws.drafts, "finish": ws.finished,
        "template_fallback_tasks": fallback, "budget": budget.as_dict(), "tool_calls": loop.tool_calls,
        "trace": trace.as_list(), "seconds": round(time.time() - t0, 2),
    })
    assert result["gate_after"] != "READY"  # invariant 8: the agent never produces READY
    if save and store is not None:
        state["agent_v2"] = result
        store.save(state)
    return result
