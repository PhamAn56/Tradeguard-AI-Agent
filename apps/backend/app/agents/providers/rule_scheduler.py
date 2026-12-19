"""V1.75 baseline: a rule-based scheduler on the SAME tools as the V2 agent (S3-08).

For each open obligation it runs a fixed script (always read the same things,
always open one task per finding, never interpret what an email means). It is
the fair comparison point for the V2 agent in the ablation (S4-08): any case
V2 solves and V1.75 does not is evidence that dynamic investigation adds value.
"""

from __future__ import annotations

import json
from collections import OrderedDict

from app.agents.providers.base import ModelTurn
from app.agents.providers.scripted import call
from app.agents.runtime.context import CLOSED_STATUSES
from app.agents.runtime.gate_bridge import obligations_view

OWNER = {"OBL-BEN": ("AP", "internal"), "OBL-COM": ("merchandiser", "merchandiser"),
         "OBL-SHP": ("forwarder", "forwarder"), "OBL-AMT": ("AP", "internal"), "OBL-BASE": ("supplier", "supplier"),
         "OBL-PR": ("AP", "internal")}


class RuleSchedulerProvider:
    name = "v1_75_rule_scheduler"
    model = "rule-scheduler/1"

    def __init__(self, workspace):
        self.ws = workspace
        self.plan: list = []
        self._built = False

    def _build(self) -> None:
        ws = self.ws
        view = obligations_view(ws.state)
        ctx = ws.ctx
        po = ((ctx.get("po") or {}).get("po_number") or {}).get("value") or ""
        inv = ((ctx.get("invoice") or {}).get("invoice_number") or {}).get("value") or ""
        pi_id = (ctx.get("payment_instruction") or {}).get("doc_id")
        steps = [[call("read_ledger")]]
        open_obl = OrderedDict((k, o) for k, o in view["obligations"].items() if o["status"] not in CLOSED_STATUSES)
        if "OBL-BEN" in open_obl:
            steps += [[call("select_skill", skill_id="SKILL-007", reason="OBL-BEN open")],
                      [call("compare_beneficiary"), call("read_master")], [call("search_emails", query=inv or po)]]
            phone = ws.master_phone()
            refs = [r["rule_id"] for r in open_obl["OBL-BEN"]["open"] if r.get("rule_id")] + ([pi_id] if pi_id else [])
            t = dict(owner_role="AP", title="Call the supplier on the master number and confirm bank details",
                     closes="OBL-BEN", evidence_refs=refs)
            if phone:
                t["callback_phone"] = phone
            steps.append([call("create_task", **t)])
        others = [k for k in open_obl if k != "OBL-BEN"]
        if others:
            steps += [[call("select_skill", skill_id="SKILL-008", reason=f"{', '.join(others)} open")],
                      [call("compare_po_revisions"), call("search_emails", query=po or inv)]]
            groups: dict[str, list] = OrderedDict()
            for k in others:
                owner, rcpt = OWNER[k]
                for f in open_obl[k]["open"]:
                    refs = [f["rule_id"]] + [e for e in (f.get("evidence") or []) if e]
                    steps.append([call("create_task", owner_role=owner, title=f"{f['rule_id']}: {f['message']}"[:290],
                                       closes=k, evidence_refs=refs)])
                    groups.setdefault(rcpt, []).append((f, refs))
            for rcpt, items in groups.items():
                body = "\n".join(f"- {f['rule_id']} {f.get('subject') or ''}: {f['message']} "
                                 f"(expected {f.get('expected')}, actual {f.get('actual')})" for f, _ in items)
                refs = sorted({r for _, rs in items for r in rs})
                steps.append([call("draft_request", recipient=rcpt, subject=f"Please check {inv or po}",
                                   body=f"Please check and correct:\n{body}", evidence_refs=refs)])
        all_refs = sorted({f["rule_id"] for o in open_obl.values() for f in o["open"] if f.get("rule_id")}) or ["SYS-001"]
        outcome = "waiting_external" if any(k in open_obl for k in ("OBL-SHP", "OBL-BASE")) else "needs_human"
        steps.append([call("finish", summary=f"Rule scheduler opened tasks for {', '.join(open_obl) or 'nothing'}.",
                           outcome=outcome, evidence_refs=all_refs)])
        self.plan = steps
        self._built = True

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        if not self._built:
            self._build()
        allowed = {t["name"] for t in tools}
        while self.plan:
            calls = [c for c in self.plan.pop(0) if c.name in allowed]
            if calls:
                return ModelTurn(tool_calls=calls)
        return ModelTurn(text="done")
