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


def _extract_doc_revisions_and_subjects(state: dict) -> tuple[dict[str, int], set[str]]:
    """Collect document revisions and line-item SKUs from the run payload for server-side fact validation."""
    payload = state.get("payload") or state.get("context") or {}
    revs: dict[str, int] = {}
    subjects: set[str] = set()
    for key in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction"):
        doc = payload.get(key)
        if not isinstance(doc, dict):
            continue
        doc_id = doc.get("doc_id")
        ver = doc.get("version")
        if isinstance(doc_id, str) and doc_id and isinstance(ver, int):
            revs[doc_id] = ver
        for line in doc.get("lines") or []:
            if isinstance(line, dict) and isinstance(line.get("sku"), str) and line["sku"].strip():
                subjects.add(line["sku"].strip())
    return revs, subjects


def confirm_proposal(store, state, principal, body, policy):
    from app.domain.confirmed_facts import (
        ConfirmedFactError,
        HumanConfirmedFact,
        validate_confirmed_fact_for_context,
    )
    from app.domain.payment_request import PaymentRequestService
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

    # Pre-validate S1 HumanConfirmedFact contract (field allowlist, revision, subject) before persisting.
    expected_revs, known_subjects = _extract_doc_revisions_and_subjects(state)
    proposed_val = fact.get("value") if "value" in fact else fact.get("proposed_value")
    # Run S2 role/principal check & audit persistence (enforces human + controller -> 403 for ap/agent)
    evidence = {"fact": fact, "valid_for": "this revision", "snapshot": state["context_hash"]}
    rec = confirm_trusted_data(store, rid, tenant, principal, fact["field"], body.get("reason"),
                               evidence_ref=fact["source_ref"], evidence=evidence,
                               reviewer=body.get("reviewer"), policy=policy)
    try:
        confirmed_fact = HumanConfirmedFact(
            fact_id=str(fact["fact_id"]),
            tenant_id=tenant,
            transaction_id=str(state.get("transaction_id") or rid),
            run_id=rid,
            field=str(fact["field"]),
            subject=fact.get("subject"),
            proposed_value=proposed_val,
            previous_value=fact.get("previous_value"),
            source_ref=str(fact["source_ref"]),
            confirmed_by=str(rec["actor_id"]),
            confirmed_role=str(rec["role"]),
            snapshot_hash=str(state["context_hash"]),
            doc_id=fact.get("doc_id"),
            doc_revision=fact.get("doc_revision"),
        )
        validate_confirmed_fact_for_context(
            confirmed_fact,
            tenant_id=tenant,
            transaction_id=str(state.get("transaction_id") or rid),
            current_snapshot_hash=str(state["context_hash"]),
            expected_doc_revisions=expected_revs or None,
            known_subjects=known_subjects or None,
        )
    except (ConfirmedFactError, ValueError) as exc:
        code = getattr(exc, "code", "invalid_confirmed_fact")
        raise ReviewError(str(exc), code) from exc

    confirmed_dump = confirmed_fact.model_dump(mode="json")
    # Confirmation is supporting review evidence only. Original documents and PO approval are NEVER mutated;
    # S4 Policy Gate still requires authoritative source documents / policy review (e.g. RULE-008 fail-closed).
    state.setdefault("confirmed_proposals", []).append({**rec["evidence"], "confirmed_fact": confirmed_dump})
    if isinstance(state.get("payload"), dict):
        state["payload"].setdefault("_confirmed_supporting_facts", []).append(confirmed_dump)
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

    # Refresh canonical PR verification snapshot (TASK A + TASK B) so confirmed_facts_hash is synchronized
    pr_doc = (state.get("payload") or {}).get("_payment_request")
    pr_id = pr_doc.get("id") if isinstance(pr_doc, dict) else None
    if pr_id:
        pr_service = PaymentRequestService(store)
        updated_pr, fresh_meta, _ = pr_service.refresh_snapshot(
            tenant,
            pr_id,
            run_context=state.get("context") or state.get("payload"),
            confirmed_facts=state.get("confirmed_proposals"),
        )
        state["payload"]["_payment_request"] = updated_pr.model_dump(mode="json")
        state["payload"]["_server_context"] = fresh_meta.model_dump(mode="json")

    store.save(state)
    return reverify(store, state, policy, persist=True)
