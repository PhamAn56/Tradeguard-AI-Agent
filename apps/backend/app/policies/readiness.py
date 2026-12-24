"""One readiness source for the Agent (S3), the API and Human Review (S2) (BRD 7, invariants 7-9).

Before, three places each worked out "is this run READY?": ``agents/runtime/gate_bridge.py`` (interim,
reads the V1 decision), ``services/review.py`` (``compute_readiness_status``) and the harness result. They
agreed only by accident. ``readiness_of(state)`` is now the single function all of them call.

Rules (fail closed, never more permissive than the evidence):

* V1 baseline run (no Payment Request): the stored V1 decision, read through the BUG-07 guard
  (``effective_decision_status``: a decision without findings verified nothing).
* V2 run (the payload carries ``_payment_request`` / ``_server_context``): only a stored S4 Policy Gate
  result counts (``record_gate_result``). Without one the run is NOT_ASSESSED (or BLOCKED if V1 blocked it); a result bound to another
  snapshot (``state_context_hash``) or malformed is ignored; READY / NEEDS_REVIEW that is not ``complete``
  becomes BLOCKED. The V1 decision can only make the answer stricter.

``record_gate_result`` writes the Gate verdict where every consumer already reads it: ``state["decision"]``
(status and findings), ``payload["_server_context"]["v2_readiness_status"]`` (S1 contract) and
``state["policy_gate"]`` (verdict, completeness, snapshot binding, per-obligation view of the ledger).

Pure functions, no I/O, no LLM. Approving stays a human act bound to the snapshot (invariant 9); a READY
here never means "pay".
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import asdict, dataclass, is_dataclass
from typing import Any

READY, NEEDS_REVIEW, NOT_ASSESSED, BLOCKED = "READY", "NEEDS_REVIEW", "NOT_ASSESSED", "BLOCKED"
VALID = (READY, NEEDS_REVIEW, NOT_ASSESSED, BLOCKED)
_RESTRICTIVENESS = {READY: 0, NEEDS_REVIEW: 1, NOT_ASSESSED: 2, BLOCKED: 3}
_V1_STATUS = {"ready_for_approval": READY, "ready": READY, "needs_review": NEEDS_REVIEW, "blocked": BLOCKED}
_CLOSED = frozenset({"PASSED", "WAIVED", "NOT_APPLICABLE"})
OBLIGATIONS = ("OBL-PR", "OBL-BASE", "OBL-COM", "OBL-SHP", "OBL-AMT", "OBL-BEN")


@dataclass(frozen=True)
class Readiness:
    status: str  # READY | NEEDS_REVIEW | NOT_ASSESSED | BLOCKED
    source: str  # "policy_gate" | "v1_decision" | "none"
    reasons: tuple[str, ...] = ()


def effective_decision_status(state: dict) -> str:
    """Decision status the review path trusts (BUG-07 guard).

    A decision without findings means nothing was verified, whatever status is stored: a run saved
    before the BUG-07 fix, or one returned from the idempotency cache, can still say READY with an
    empty findings list. Only ``blocked`` stays as stored (it is the safe direction)."""
    d = state.get("decision") or {}
    status = d.get("status") or "not_assessed"
    if not d.get("findings") and status != "blocked":
        return "not_assessed"
    return status


def is_v2_run(state: Mapping[str, Any]) -> bool:
    payload = state.get("payload")
    return isinstance(payload, dict) and ("_payment_request" in payload or isinstance(payload.get("_server_context"), dict))


def _most_restrictive(*statuses: str) -> str:
    return max(statuses, key=lambda s: _RESTRICTIVENESS.get(s, _RESTRICTIVENESS[BLOCKED]))


def _v1_status(state: dict) -> str:
    if not isinstance(state.get("decision"), dict):
        return NOT_ASSESSED
    return _V1_STATUS.get(str(effective_decision_status(state)).strip().lower(), NOT_ASSESSED)


def stored_gate(state: Mapping[str, Any]) -> dict[str, Any] | None:
    """The S4 verdict recorded on this run, or None if absent, malformed or bound to another snapshot."""
    pg = state.get("policy_gate")
    if not isinstance(pg, dict) or pg.get("readiness") not in VALID or not isinstance(pg.get("complete"), bool):
        return None
    bound, current = pg.get("state_context_hash"), state.get("context_hash")
    if not isinstance(bound, str) or not bound or bound != current:
        return None
    return pg


def readiness_of(state: dict) -> Readiness:
    """The readiness every consumer uses (see the module docstring for the rules)."""
    v1 = _v1_status(state)
    if not is_v2_run(state):
        return Readiness(v1, "v1_decision")
    pg = stored_gate(state)
    if pg is None:
        # Nothing verified the V2 obligations: never better than NOT_ASSESSED, but a V1 BLOCKED is a real stop.
        return Readiness(_most_restrictive(NOT_ASSESSED, v1), "none",
                         ("the S4 Policy Gate has not assessed this Payment Request "
                          "(or its result no longer matches this snapshot)",))
    gate = pg["readiness"]
    reasons = tuple(str(x) for x in (pg.get("gate") or {}).get("reasons") or ())
    if not pg["complete"] and gate in (READY, NEEDS_REVIEW):
        return Readiness(BLOCKED, "policy_gate", ("verification incomplete; READY / NEEDS_REVIEW denied", *reasons))
    return Readiness(_most_restrictive(gate, v1), "policy_gate", reasons)


def obligations_of(state: dict) -> dict[str, Any] | None:
    """Per-obligation view from the stored Gate ledger (None when there is none to show)."""
    pg = stored_gate(state)
    if pg is None or not isinstance(pg.get("obligations"), dict):
        return None
    out: dict[str, dict[str, Any]] = {}
    for obl in OBLIGATIONS:
        entry = pg["obligations"].get(obl) or {"status": "PENDING", "open": []}
        out[obl] = {"status": entry["status"], "open": list(entry.get("open") or [])}
    return {"gate": readiness_of(state).status, "obligations": out, "source": "S4 Policy Gate ledger"}


def _ledger_obligations(ledger: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for o in ledger.get("obligations") or []:
        open_rules = [
            {"rule_id": r.get("rule_id"), "status": r.get("status"), "severity": r.get("level"),
             "subject": ", ".join(r.get("open_subjects") or r.get("missing_subjects") or []) or None,
             "message": (r.get("messages") or [""])[0]}
            for r in o.get("rule_results") or []
            if r.get("applicable", True) and r.get("status") not in _CLOSED
        ]
        out[str(o.get("id"))] = {"status": o.get("status"), "open": open_rules}
    return out


def record_gate_result(state: dict, result: Any) -> dict:
    """A new state with the Policy Gate verdict recorded (``result``: a VerificationResult or its dict)."""
    res = asdict(result) if is_dataclass(result) and not isinstance(result, type) else dict(result)
    if res.get("readiness") not in VALID or not isinstance(res.get("complete"), bool):
        raise ValueError("gate result has no valid readiness / complete")
    out = copy.deepcopy(state)
    raw = res.get("raw_result") or {}
    ledger = raw.get("ledger") or {}
    out["policy_gate"] = {
        "readiness": res["readiness"], "decision": res.get("decision"), "complete": res["complete"],
        "engine_used": res.get("engine_used"), "state_context_hash": state.get("context_hash"),
        "rules": {o["id"]: o.get("rule_results", []) for o in ledger.get("obligations", [])},
        "waivers_rejected": raw.get("waivers_rejected", []),
        "ledger_context_hash": ledger.get("context_hash"), "gate": raw.get("gate"),
        "stop_reason": raw.get("stop_reason"), "obligations": _ledger_obligations(ledger),
    }
    out["decision"] = {**(state.get("decision") or {}), "status": res.get("decision"),
                       "findings": list(res.get("findings") or []), "engine_used": res.get("engine_used")}
    payload = out.get("payload")
    sc = payload.get("_server_context") if isinstance(payload, dict) else None
    if isinstance(sc, dict):
        sc["v2_readiness_status"] = res["readiness"]
        sc["pending_v2_obligations"] = [] if res["complete"] and res["readiness"] != NOT_ASSESSED else (
            sc.get("pending_v2_obligations") or ["OBL-PR", "OBL-AMT"])
    return out
