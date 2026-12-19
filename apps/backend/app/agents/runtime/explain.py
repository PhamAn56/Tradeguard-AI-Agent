"""SKILL-011 Evidence Explanation (S3-06, P1 minimum).

Explains the gate for AP (detailed) or a CFO (short). Template first and always
available; an LLM version is accepted only if every sentence ends with a source
in [brackets] that exists in the case, and it states the gate exactly.
"""

from __future__ import annotations

import json
import re
from typing import Optional

from app.agents.providers.base import ModelProvider, ProviderError
from app.agents.runtime.gate_bridge import obligations_view

GATE_VI = {"READY": "Sẵn sàng duyệt", "NEEDS_REVIEW": "Cần xem xét", "BLOCKED": "Bị chặn", "NOT_ASSESSED": "Chưa đánh giá"}


def _known_refs(state: dict, view: dict) -> set[str]:
    refs = set()
    for o in view["obligations"].values():
        for f in o["open"]:
            if f.get("rule_id"):
                refs.add(f["rule_id"])
            refs |= {e for e in (f.get("evidence") or []) if e}
    agent = state.get("agent_v2") or {}
    for x in agent.get("tasks", []) + agent.get("drafts", []) + agent.get("facts", []):
        refs |= {str(r) for r in x.get("evidence_refs", [])} | ({x["source_ref"]} if x.get("source_ref") else set())
    return refs


def template(state: dict, audience: str = "ap") -> dict:
    view = obligations_view(state)
    gate = view["gate"]
    lines = [f"Gate: {gate} [{'SYS-001' if gate == 'NOT_ASSESSED' else 'ledger'}]"]
    items = [(k, f) for k, o in view["obligations"].items() for f in o["open"]]
    items.sort(key=lambda kf: {"critical": 0, "major": 1, "minor": 2}.get(kf[1]["severity"], 3))
    if audience == "cfo":
        crit = [f for _, f in items if f["severity"] == "critical"]
        lines.append(f"{len(items)} open finding(s), {len(crit)} critical [ledger]")
        for f in crit[:2]:
            lines.append(f"{f['message']} [{f['rule_id']}]")
    else:
        for k, f in items:
            ev = (f.get("evidence") or [f["rule_id"]])[0]
            lines.append(f"{k}: {f['message']} (expected {f.get('expected')}, actual {f.get('actual')}) [{f['rule_id']}] [{ev}]")
        for t in (state.get("agent_v2") or {}).get("tasks", []):
            lines.append(f"Task for {t['owner_role']}: {t['title']} [{t['evidence_refs'][0]}]")
    return {"source": "template", "gate": gate, "audience": audience, "sentences": lines}


def validate(sentences: list[str], gate: str, known: set[str]) -> Optional[str]:
    if not sentences or gate not in sentences[0]:
        return "first sentence must state the gate"
    for s in sentences:
        cites = re.findall(r"\[([^\]]+)\]", s)
        if not cites:
            return f"sentence without a source: {s[:60]}"
        if not all(c in known or c in ("ledger", "SYS-001") for c in cites):
            return f"unknown source in: {s[:60]}"
    return None


def explain(state: dict, audience: str = "ap", provider: Optional[ModelProvider] = None) -> dict:
    base = template(state, audience)
    if provider is None:
        return base
    view = obligations_view(state)
    known = _known_refs(state, view)
    prompt = ("Explain this payment case for " + ("a CFO in at most 4 sentences" if audience == "cfo" else "AP, every open finding")
              + ". One sentence per line. First line states the gate exactly. End every sentence with its source in "
              "square brackets, using only these ids: " + ", ".join(sorted(known | {"ledger"})) + ".\n\nCASE:\n"
              + json.dumps({"ledger": view, "agent": {k: (state.get("agent_v2") or {}).get(k) for k in ("tasks", "facts")}},
                           ensure_ascii=False, default=str)[:12000])
    try:
        turn = provider.complete("You explain verification results. You never change them.",
                                 [{"role": "user", "content": prompt}], [])
    except ProviderError as e:
        return {**base, "fallback_reason": f"provider: {e}"}
    sentences = [s.strip() for s in (turn.text or "").splitlines() if s.strip()]
    err = validate(sentences, view["gate"], known)
    if err:
        return {**base, "fallback_reason": err}
    return {"source": "llm", "gate": view["gate"], "audience": audience, "sentences": sentences}
