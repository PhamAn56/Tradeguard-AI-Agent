"""Human actions on an open run. The caller holds the review transaction."""
from datetime import datetime, timezone
import hashlib
import json

from app.core.redaction import redact_text
from app.services.review import (ReviewError, confirm_trusted_data, reverify,
                                 waiver_snapshot, _OPEN_REVIEW_STATUSES)


def proposal_key(state, fact):
    agent = state.get("agent_v2") or {}
    data = [state["run_id"], state["context_hash"], waiver_snapshot(state), agent.get("round"), fact]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def revoke(store, state, seq, actor, reason, policy):
    rid, tenant = state["run_id"], state["tenant_id"]
    if state["status"] not in _OPEN_REVIEW_STATUSES:
        raise ReviewError("Run closed")
    if not any(w["seq"] == seq and not w.get("revoked_at") for w in store.list_waivers(rid, tenant)):
        raise ReviewError("Unknown or revoked waiver")
    store._x("INSERT INTO waiver_revocations VALUES (?,?,?,?,?)",
             (rid, seq, datetime.now(timezone.utc).isoformat(), actor, redact_text(reason)))
    store.add_step(rid, "waiver_revoked", True, detail=f"Waiver {seq} revoked by {actor}")
    store.invalidate_approval_steps(rid, tenant)
    if state["status"] == "pending_second_approval":
        store.set_status(rid, "awaiting_review")
    return reverify(store, store.load(rid, tenant), policy, persist=True)


def confirm_proposal(store, state, principal, body, policy):
    from app.tools.registry.case_tools import PROPOSABLE_FIELDS
    rid, tenant = state["run_id"], state["tenant_id"]
    if state["status"] not in _OPEN_REVIEW_STATUSES or not waiver_snapshot(state):
        raise ReviewError("Evaluate an open run first")
    if set(body) - {"fact_id", "key", "reason", "reviewer"}:
        raise ReviewError("Only a stored proposal may be confirmed")
    facts = (state.get("agent_v2") or {}).get("facts", [])
    fact = next((f for f in facts if f["fact_id"] == body.get("fact_id")
                 and proposal_key(state, f) == body.get("key")), None)
    if not fact or fact.get("field") not in PROPOSABLE_FIELDS or not fact.get("source_ref"):
        raise ReviewError("Unknown or stale proposal")
    fresh = reverify(store, state, policy, persist=False)
    if waiver_snapshot(fresh) != waiver_snapshot(state):
        raise ReviewError("Evidence changed, evaluate again")
    evidence = {"fact": fact, "valid_for": "this revision", "snapshot": state["context_hash"]}
    rec = confirm_trusted_data(store, rid, tenant, principal, fact["field"], body.get("reason"),
                               evidence_ref=fact["source_ref"], evidence=evidence,
                               reviewer=body.get("reviewer"), policy=policy)
    # Confirmation is review evidence only. S4 still requires the source documents.
    state.setdefault("confirmed_proposals", []).append(rec["evidence"])
    for w in store.list_waivers(rid, tenant):
        if not w.get("revoked_at"):
            store._x("INSERT INTO waiver_revocations VALUES (?,?,?,?,?)",
                     (rid, w["seq"], datetime.now(timezone.utc).isoformat(), rec["actor_id"], "Snapshot changed"))
    state["context_hash"] = hashlib.sha256(
        json.dumps([evidence, rec["seq"]], sort_keys=True).encode()).hexdigest()
    state.pop("agent_v2", None)
    state.pop("policy_gate", None)
    state["status"] = "awaiting_review"
    store.invalidate_approval_steps(rid, tenant)
    store.save(state)
    return reverify(store, state, policy, persist=True)
