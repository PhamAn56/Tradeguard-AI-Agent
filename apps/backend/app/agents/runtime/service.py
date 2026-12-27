"""Evaluate one run: verify first, then let the Agent investigate what is still open.

    1. V2 run without a current S4 verdict -> run the Policy Gate (mandatory checks, no LLM)
    2. readiness == READY                 -> stop: zero investigation model calls
    3. no investigation skill applies     -> stop: say which human/external action is needed
    4. otherwise                          -> the model activates one *eligible* skill at a time
                                             (select_skill), sees only that skill's tools, and every
                                             call goes through the S2 harness (permission, budget,
                                             breaker, timeout, guardrail, audit)

Verification and investigation are reported separately. Nothing the Agent records
changes readiness; a later human action (confirm, waiver, revision) is followed by
re-verification on the server, and /evaluate can then resume the investigation.
If no model is configured, the V1.75 scheduler runs on the same tools and the
result says so (actual_variant / provider_mode).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

from app.agents.providers import anthropic_provider
from app.agents.providers.base import ModelProvider, ProviderError
from app.agents.providers.rule_scheduler import RuleSchedulerProvider
from app.agents.runtime.agent_loop import run_loop
from app.agents.runtime.context import CLOSED_STATUSES, ExecutionContext
from app.agents.runtime.gate_bridge import gate_of, obligations_view, open_obligations
from app.harness.budget import BudgetCounter, Limits, NoProgressDetector
from app.harness.dispatch import harnessed_dispatch
from app.harness.orchestrator import AgentHarness
from app.harness.stop_reasons import ABNORMAL, StopReason
from app.harness.trace import TraceWriter
from app.policies.readiness import is_v2_run, readiness_of, stored_gate
from app.skills.registry.loader import active_skills
from app.tools.registry.case_tools import build_registry, build_workspace, mask

PROMPT = (Path(__file__).resolve().parents[1] / "prompts" / "system.md").read_text(encoding="utf-8")
TOOLS = build_registry()


def _system(ec: ExecutionContext) -> str:
    lines = [PROMPT, "\nEligible skills for this case (activate one with select_skill; its tools appear after that):"]
    for c in ec.catalog():
        lines.append(f"- {c['skill_id']} {c['name']} -- for {', '.join(c['open_obligations_matched'])}")
    return "\n".join(lines)


def _brief(state: dict, view: dict, ec: ExecutionContext, previous: Optional[dict]) -> str:
    lines = [f"Transaction {state.get('transaction_id')} (run {state.get('run_id')}). Readiness: {view['gate']}.",
             "Open obligations:"]
    for k, o in view["obligations"].items():
        if o["status"] in CLOSED_STATUSES:
            continue
        lines.append(f"- {k} {o['status']}: " + "; ".join(f"{f.get('rule_id')} {f.get('subject') or ''} {f.get('message') or ''}"
                                                         for f in (o.get("open") or [])[:6]))
    if previous:
        lines.append(f"Previous investigation (round {previous.get('round', 1)}, stop {previous.get('stop_reason')}): "
                     f"{((previous.get('finish') or {}).get('summary') or '')[:400]} "
                     f"Open tasks then: {[t.get('title') for t in previous.get('tasks') or []][:5]}. "
                     "Check what changed before repeating work.")
    lines.append(f"Eligible skills: {', '.join(ec.eligible)}. Start with select_skill, then read_ledger.")
    return mask("\n".join(lines))


def live_provider() -> Any:
    """The configured live model provider, or a reason string when none is usable.

    TG_AGENT_PROVIDER=gemini|openai_compat opts in to an OpenAI-compatible API; otherwise Anthropic."""
    from app.agents.providers import openai_compat_provider as oc  # noqa: PLC0415

    if oc.selected_preset():
        if not oc.available():
            return f"TG_AGENT_PROVIDER={oc.selected_preset()} but its key/model is not set"
        try:
            return oc.OpenAICompatProvider()
        except ProviderError as e:
            return str(e)
    if anthropic_provider.available():
        try:
            return anthropic_provider.AnthropicProvider()
        except ProviderError as e:
            return str(e)
    return "no LLM configured (set ANTHROPIC_API_KEY and install the 'agent' extra, or TG_AGENT_PROVIDER=gemini)"


def pick_provider(variant: str, ws, provider: Optional[ModelProvider]) -> tuple[Any, str, str, Optional[str]]:
    """(provider, variant, provider_mode, note). provider_mode: live | injected | deterministic | deterministic_fallback.

    'injected' = a provider passed in by the caller (tests, mocks): never reported as a live V2 run."""
    if variant == "v1_75":
        return RuleSchedulerProvider(ws), "v1_75", "deterministic", None
    if provider is not None:
        return provider, "v2", "injected", None
    live = live_provider()
    if isinstance(live, str):
        note = live
    else:
        return live, "v2", "live", None
    return RuleSchedulerProvider(ws), "v1_75", "deterministic_fallback", f"fallback to V1.75: {note}"


def _verify_first(state: dict, store: Any) -> tuple[dict, dict]:
    """Mandatory verification before any investigation (A-02). Never LLM, fails closed."""
    info: dict[str, Any] = {"gate_run_now": False}
    if is_v2_run(state) and stored_gate(state) is None and store is not None and state.get("run_id"):
        try:
            from app.policies.evaluate import evaluate_run  # noqa: PLC0415 -- S4 entry point
            state = evaluate_run(store, state["run_id"], state.get("tenant_id"))
            info["gate_run_now"] = True
        except Exception as e:  # noqa: BLE001 -- the run stays NOT_ASSESSED, never promoted
            info["gate_error"] = type(e).__name__
    r = readiness_of(state)
    view = obligations_view(state)
    info.update({"readiness": r.status, "source": r.source, "reasons": list(r.reasons),
                 "snapshot": state.get("context_hash"),
                 "obligations": {k: o["status"] for k, o in view["obligations"].items()}})
    return state, info


def _skill_results(ws, ec: ExecutionContext, stop: StopReason) -> list[dict]:
    out = []
    for sid, sk in ec.eligible.items():
        mine = lambda xs: [x for x in xs if x.get("skill_id") == sid]  # noqa: E731
        facts, tasks, drafts = mine(ws.facts), mine(ws.tasks), mine(ws.drafts)
        if not (facts or tasks or drafts or any(h["skill_id"] == sid for h in ec.history)):
            continue
        refs = sorted({str(r) for x in tasks + drafts for r in x.get("evidence_refs", [])}
                      | {f["source_ref"] for f in facts})
        out.append({"skill_id": sid, "goal": sorted(set(sk.activates_on) & set(ec.open_obligations)),
                    "proposed_facts": facts, "tasks": tasks, "drafts": drafts, "evidence": refs,
                    "needs_human": bool(facts or tasks), "stop_reason": stop.value})
    return out


def evaluate(state: dict, store: Any = None, provider: Optional[ModelProvider] = None, variant: str = "v2",
             limits: Optional[Limits] = None, emails: Optional[list[dict]] = None, save: bool = True,
             harness: Optional[AgentHarness] = None, memory_enabled: bool = True) -> dict:
    t0 = time.time()
    previous = state.get("agent_v2") if isinstance(state.get("agent_v2"), dict) and state["agent_v2"].get("ran") else None
    state, verification = _verify_first(state, store)
    gate = verification["readiness"]
    view = obligations_view(state)
    result: dict[str, Any] = {"run_id": state.get("run_id"), "gate_before": gate, "gate_after": gate,
                              "requested_variant": variant, "planned_variant": variant, "ran": False,
                              "memory_enabled": memory_enabled,
                              "verification": verification,
                              "round": (previous.get("round", 1) + 1) if previous else 1}
    if gate == "READY":
        result["reason"] = "gate READY: all mandatory obligations passed, the agent is not started"
        return result
    opens = open_obligations(state)
    eligible = {s.skill_id: s for s in active_skills(opens)}
    if not eligible:
        from app.agents.resolution_agent.resolution import build_resolution  # noqa: PLC0415 -- V1 templates
        result.update({"reason": f"no investigation skill covers {opens}; a person or a new document must close them",
                       "open_obligations": opens, "template_fallback_tasks": build_resolution(state)["tasks"]})
        return result

    ws = build_workspace(state, store, extra_emails=emails, memory_enabled=memory_enabled)
    ec = ExecutionContext(tenant_id=state.get("tenant_id"), run_id=state.get("run_id"),
                          transaction_id=state.get("transaction_id"), snapshot=state.get("context_hash"),
                          open_obligations=opens, eligible=eligible)
    ws.exec_ctx = ec
    prov, used, mode, note = pick_provider(variant, ws, provider)
    limits = limits or Limits()
    budget, nop = BudgetCounter(limits), NoProgressDetector(limits.max_no_progress)
    trace = TraceWriter(state.get("run_id") or "adhoc")
    skill_ids = list(eligible)
    harness = harness or AgentHarness()
    session = harness.start_session(run_id=state.get("run_id"), tenant_id=state.get("tenant_id"),
                                    principal_type="agent", actor_id=f"agent:{ec.execution_id}", store=store)
    dispatch = harnessed_dispatch(harness, session, TOOLS, ec.allowed, ws, budget, skill_ids)
    trace.add(kind="model", skill_ids=skill_ids,
              detail=f"open {opens}; eligible {skill_ids}; tools only after select_skill; via S2 harness")

    loop = run_loop(prov, _system(ec), _brief(state, view, ec, previous),
                    lambda: [t.as_model_tool() for t in TOOLS.specs_for(ec.allowed)],
                    dispatch, budget, nop, trace, skill_ids, lambda: ws.finished is not None)

    stop = loop.stop_reason
    if stop == StopReason.COMPLETED and ws.finished:
        stop = {"needs_human": StopReason.WAITING_HUMAN, "waiting_external": StopReason.WAITING_EXTERNAL}.get(
            ws.finished["outcome"], StopReason.COMPLETED)
    fallback = None
    if stop in ABNORMAL or not ws.tasks:
        from app.agents.resolution_agent.resolution import build_resolution  # noqa: PLC0415 -- V1 templates
        fallback = build_resolution(state)["tasks"]
    result.update({
        "ran": True, "variant": used, "actual_variant": "v2" if used == "v2" else "v1_75_rule_scheduler",
        "provider_mode": mode, "provider": getattr(prov, "name", "?"), "model": getattr(prov, "model", "?"),
        "note": note, "skills": skill_ids, "eligible_skills": skill_ids, "active_skill": ec.active_skill_id,
        "skill_activations": ec.history, "allowlist": sorted(ec.allowed), "open_obligations": opens,
        "execution": ec.as_dict(), "harness_session": session.snapshot(),
        "stop_reason": stop.value, "stop_detail": loop.detail, "final_text": mask(loop.final_text)[:2000],
        "investigation": {"skill_results": _skill_results(ws, ec, stop), "stop_reason": stop.value},
        "facts": ws.facts, "tasks": ws.tasks, "drafts": ws.drafts, "finish": ws.finished,
        "template_fallback_tasks": fallback, "budget": budget.as_dict(), "tool_calls": loop.tool_calls,
        "trace": trace.as_list(), "seconds": round(time.time() - t0, 2),
    })
    assert result["gate_after"] != "READY"  # invariant 8: the agent never produces READY
    if save and store is not None:
        state["agent_v2"] = result
        store.save(state)
    return result
