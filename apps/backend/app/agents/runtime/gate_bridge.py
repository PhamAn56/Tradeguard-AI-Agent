"""Interim bridge from the V1 decision to a V2 obligation/gate view.

S4-Rules (Hợp) owns the Obligation Ledger (S4-02) and the deterministic Policy Gate
(S4-03) in `app/policies/`. Until those land, the Agent reads this read-only
view built from the V1 decision. It never computes READY on its own: the gate
here is copied from the deterministic V1 result, and a missing decision maps to
NOT_ASSESSED.
"""

from __future__ import annotations

from typing import Any

from app.policies import catalog  # one rule -> obligation map (S4-A)
from app.policies.readiness import is_v2_run, obligations_of, readiness_of, stored_gate

CLOSED = frozenset({"PASSED", "WAIVED", "NOT_APPLICABLE"})

OBLIGATIONS = ["OBL-PR", "OBL-BASE", "OBL-COM", "OBL-SHP", "OBL-AMT", "OBL-BEN"]

V1_TO_GATE = {"ready_for_approval": "READY", "needs_review": "NEEDS_REVIEW", "blocked": "BLOCKED"}


def obligation_of(rule_id: str) -> str:
    """OBL-xxx of a finding's rule, from the catalog (a V1 code or a RULE id; ``catalog.RULE_TO_OBL``).

    Only the interim view (no stored Gate result) uses this. A code the catalog does not map to one obligation
    (SYS-001 / RULE-028 belongs to the failed tool's obligations, unknown codes) keeps the previous fail-closed
    fallback by prefix, ending in OBL-PR."""
    obl = catalog.RULE_TO_OBL.get(catalog.V1_TO_RULE.get(rule_id, rule_id))
    if obl is not None:
        return obl.value
    if rule_id.startswith("DOC-"):
        return "OBL-COM"
    if rule_id.startswith("SHP-"):
        return "OBL-SHP"
    return "OBL-PR"


def _pending_v2_obligations(state: dict) -> list[str]:
    """Return mandatory V2 obligations not yet assessed by S4 Policy Gate for a Payment Request run."""
    payload = state.get("payload") or {}
    if not isinstance(payload, dict):
        return []
    sc = payload.get("_server_context")
    has_pr = "_payment_request" in payload
    if isinstance(sc, dict) and sc.get("v2_readiness_status") == "NOT_ASSESSED":
        return list(sc.get("pending_v2_obligations") or ["OBL-PR", "OBL-AMT"])
    if has_pr:
        return ["OBL-PR", "OBL-AMT"]
    return []


def gate_of(state: dict) -> str:
    """The run's readiness; one source shared with the API and Human Review (``policies.readiness``)."""
    return readiness_of(state).status


def obligations_view(state: dict) -> dict[str, Any]:
    if stored_gate(state) is not None:  # the S4 ledger is the truth once the Gate has run
        view = obligations_of(state)
        if view is not None:
            return view
    d = state.get("decision") or {}
    obl: dict[str, dict] = {o: {"status": "PASSED", "open": []} for o in OBLIGATIONS}
    if not d.get("findings") or is_v2_run(state):
        # V2 run without a stored S4 verdict: nothing is PASSED until the Gate says so (INT-04 / A-02)
        for o in obl.values():
            o["status"] = "PENDING"
    for pending_obl in _pending_v2_obligations(state):
        if pending_obl in obl:
            obl[pending_obl]["status"] = "PENDING"
    for f in d.get("findings", []):
        if f["outcome"] == "pass" or f.get("severity") == "info":
            continue
        o = obl[obligation_of(f["rule_id"])]
        o["status"] = "FAILED" if f["outcome"] == "fail" and o["status"] != "FAILED" else (
            o["status"] if o["status"] == "FAILED" else "ABSTAIN")
        o["open"].append({"rule_id": f["rule_id"], "severity": f["severity"], "outcome": f["outcome"],
                          "subject": f.get("subject"), "message": f["message"],
                          "expected": f.get("expected"), "actual": f.get("actual"),
                          "evidence": [e.get("doc_id") for e in f.get("evidence", [])][:3]})
    return {"gate": gate_of(state), "obligations": obl,
            "source": "interim view from the V1 decision (S4 ledger pending)"}


def open_obligations(state: dict) -> list[str]:
    v = obligations_view(state)["obligations"]
    return [k for k, o in v.items() if o["status"] not in ("PASSED", "WAIVED", "NOT_APPLICABLE")]
