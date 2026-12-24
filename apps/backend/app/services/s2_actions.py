"""Human actions on an open run. The caller holds the review transaction."""
import hashlib
import json
from contextlib import nullcontext
from datetime import UTC, datetime

from app.core.redaction import redact_text
from app.memory import experience
from app.services.review import (
    _OPEN_REVIEW_STATUSES,
    ReviewError,
    _audit,
    _deny,
    _resolve_actor_id,
    confirm_trusted_data,
    reverify,
    waiver_snapshot,
)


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
             (rid, seq, datetime.now(UTC).isoformat(), actor, redact_text(reason)))
    store.add_step(rid, "waiver_revoked", True, detail=f"Waiver {seq} revoked by {actor}")
    store.invalidate_approval_steps(rid, tenant)
    if state["status"] == "pending_second_approval":
        store.set_status(rid, "awaiting_review")
    return reverify(store, store.load(rid, tenant), policy, persist=True)


def revoke_memory(store, run_id, tenant, principal, mem_id, reason, reviewer=None):
    """Controller-only rollback of one lesson, addressed through the run it was learned from."""
    if principal.principal_type != "human" or principal.role != "controller":
        _deny(store, run_id, tenant, principal=principal, event_type="memory_revoke",
              reason_code="controller_role_required", message="Controller required to revoke memory",
              detail={"requested": mem_id})
    mem = next((m for m in experience.list_all(store, tenant)
                if m["mem_id"] == mem_id and m["provenance"]["run_id"] == run_id), None)
    if mem is None:
        raise ReviewError("No such memory for this run", "not_found")
    actor, reason = _resolve_actor_id(principal, reviewer), str(reason or "").strip()
    if not actor or not reason:
        raise ReviewError("Reviewer and reason required", "missing_reason")
    try:
        mem = experience.revoke(store, tenant_id=tenant, mem_id=mem_id, actor_id=actor, reason=reason)
    except experience.MemoryRefused as exc:
        raise ReviewError(str(exc), "already_revoked") from exc
    _audit(store, run_id, tenant, principal=principal, event_type="memory_revoke", allowed=True,
           reason_code="memory_revoked", detail={"mem_id": mem_id, "actor_id": actor})
    return mem


def confirm_no_prior_payments(store, state, principal, source, reviewer=None):
    """Controller attests, naming the source checked, that nothing was paid on this invoice yet (RULE-025 / 036).

    Only fills a gap: a history already on file is never overwritten. The run must be evaluated again after it."""
    from app.domain.payment_request import PaymentRequestService
    from app.schemas.v2_contracts import PaymentHistoryStatus

    rid, tenant = state["run_id"], state["tenant_id"]
    if principal.principal_type != "human" or principal.role != "controller":
        _deny(store, rid, tenant, principal=principal, event_type="payment_history_confirm",
              reason_code="controller_role_required", message="Controller required to confirm payment history")
    if state["status"] not in _OPEN_REVIEW_STATUSES:
        raise ReviewError("Run closed", "not_reviewable")
    actor, source = _resolve_actor_id(principal, reviewer), redact_text(str(source or "").strip())
    if not actor or not source:
        raise ReviewError("Reviewer and source required", "missing_source")
    svc = PaymentRequestService(store)
    pr = svc.get(tenant, ((state.get("payload") or {}).get("_payment_request") or {}).get("id") or "")
    if pr is None:
        raise ReviewError("Run has no Payment Request", "not_found")
    key = (tenant, pr.supplier_id, pr.invoice_ref, pr.currency)
    try:
        svc.confirm_no_prior_payments(*key, confirmed_by=actor, source=source, only_if_unknown=True)
    except ValueError as exc:
        raise ReviewError("Payment history is already on file", "history_on_file") from exc
    # Payment history changed: invalidate any prior approval steps & stale verdicts so re-verification is mandatory
    store.invalidate_approval_steps(rid, tenant)
    state.pop("policy_gate", None)
    state.pop("agent_v2", None)
    if state.get("status") == "pending_second_approval":
        state["status"] = "awaiting_review"
    store.save(state)
    _audit(store, rid, tenant, principal=principal, event_type="payment_history_confirm", allowed=True,
           reason_code="confirmed_none", detail={"payment_request": pr.id, "actor_id": actor, "source": source})


def _extract_server_registries(state: dict, store) -> tuple[dict[str, int], set[str], set[str], dict[str, str]]:
    """Resolve document revisions, known SKUs, and server-side evidence refs + content (docs + emails)."""
    from app.tools.registry.case_tools import build_workspace

    payload = state.get("payload") or state.get("context") or {}
    revs: dict[str, int] = {}
    subjects: set[str] = set()
    evidence_contents: dict[str, str] = {}
    for key in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction"):
        doc = payload.get(key)
        if not isinstance(doc, dict):
            continue
        doc_id = doc.get("doc_id")
        ver = doc.get("version")
        if isinstance(doc_id, str) and doc_id and isinstance(ver, int):
            revs[doc_id] = ver
            evidence_contents[doc_id] = json.dumps(doc, sort_keys=True, default=str)
        for line in doc.get("lines") or []:
            if isinstance(line, dict) and isinstance(line.get("sku"), str) and line["sku"].strip():
                subjects.add(line["sku"].strip())
    ws = build_workspace(state, store)
    for e in ws.emails:
        eid = e.get("email_id")
        if eid:
            ref = f"email:{eid}"
            evidence_contents[ref] = f"{e.get('subject') or ''}\n{e.get('body') or ''}".strip()
    evidence_refs = set(evidence_contents.keys())
    return revs, subjects, evidence_refs, evidence_contents


def confirm_proposal(store, state, principal, body, policy):
    from app.core.config import load_approval_policy
    from app.domain.confirmed_facts import (
        LINE_ITEM_FACT_FIELDS,
        ConfirmedFactError,
        HumanConfirmedFact,
        validate_confirmed_fact_for_context,
    )
    from app.domain.payment_request import PaymentRequestService
    from app.services.review import ReviewForbiddenError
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

    # 1. Pre-check principal/role/tenant BEFORE any DB writes (preserving 403 for ap/agent with zero side effects)
    eff_policy = policy or load_approval_policy()
    if principal is None or principal.principal_type != "human":
        raise ReviewForbiddenError("AI Agent principal is forbidden from confirming trusted data", "agent_forbidden")
    if getattr(principal, "tenant_id", None) and principal.tenant_id != tenant:
        raise ReviewForbiddenError("Principal tenant does not match run tenant", "tenant_mismatch")
    role = (principal.role or "").strip().lower()
    rp = eff_policy.roles.get(role)
    if rp is None or not rp.can_confirm_trusted_data:
        raise ReviewForbiddenError(
            f"Role '{role}' is not allowed to confirm trusted data; controller required",
            "controller_role_required",
        )
    actor_id = _resolve_actor_id(principal, body.get("reviewer"))
    if not actor_id:
        raise ReviewForbiddenError("actor_id is required", "missing_actor_id")

    # 2. Pre-validate S1 HumanConfirmedFact contract BEFORE ANY DB WRITE (zero bypass on empty email registry)
    expected_revs, known_subjects, evidence_refs, evidence_contents = _extract_server_registries(state, store)
    proposed_val = fact.get("value") if "value" in fact else fact.get("proposed_value")
    source_ref = str(fact["source_ref"]).strip()
    doc_id = fact.get("doc_id")
    doc_revision = fact.get("doc_revision")
    # For non-line-item facts omitting doc_id/doc_revision, bind to server-side PO baseline if present
    if doc_id is None and doc_revision is None and str(fact["field"]).strip().lower() not in LINE_ITEM_FACT_FIELDS:
        po_doc = (state.get("payload") or {}).get("po") or {}
        if isinstance(po_doc, dict) and po_doc.get("doc_id") in expected_revs:
            doc_id = po_doc["doc_id"]
            doc_revision = expected_revs[doc_id]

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
            source_ref=source_ref,
            confirmed_by=actor_id,
            confirmed_role=role,
            snapshot_hash=str(state["context_hash"]),
            doc_id=doc_id,
            doc_revision=doc_revision,
        )
        validate_confirmed_fact_for_context(
            confirmed_fact,
            tenant_id=tenant,
            transaction_id=str(state.get("transaction_id") or rid),
            current_snapshot_hash=str(state["context_hash"]),
            expected_doc_revisions=expected_revs,
            known_subjects=known_subjects,
            known_evidence_refs=evidence_refs,
            evidence_contents=evidence_contents,
            require_strict_bindings=True,
        )
    except (ConfirmedFactError, ValueError) as exc:
        code = getattr(exc, "code", "invalid_confirmed_fact")
        raise ReviewError(str(exc), code) from exc

    # 3. Atomic persistence under SAVEPOINT so any failure rolls back all DB mutations cleanly
    tx_ctx = (
        nullcontext()
        if getattr(store, "_review_transaction", False) or not hasattr(store, "review_transaction")
        else store.review_transaction(rid, tenant)
    )
    sp = "confirm_proposal_sp"
    with tx_ctx:
        store._x(f"SAVEPOINT {sp}", ())
        try:
            evidence = {"fact": fact, "valid_for": "this revision", "snapshot": state["context_hash"]}
            rec = confirm_trusted_data(store, rid, tenant, principal, fact["field"], body.get("reason"),
                                       evidence_ref=source_ref, evidence=evidence,
                                       reviewer=body.get("reviewer"), policy=eff_policy)
            confirmed_dump = confirmed_fact.model_dump(mode="json")
            # Confirmation is supporting review evidence only. Original documents and PO approval are NEVER mutated;
            # S4 Policy Gate still requires authoritative source documents / policy review (e.g. RULE-008 fail-closed).
            state.setdefault("confirmed_proposals", []).append({**rec["evidence"], "confirmed_fact": confirmed_dump})
            if isinstance(state.get("payload"), dict):
                state["payload"].setdefault("_confirmed_supporting_facts", []).append(confirmed_dump)
            for w in store.list_waivers(rid, tenant):
                if not w.get("revoked_at"):
                    store._x("INSERT INTO waiver_revocations VALUES (?,?,?,?,?)",
                             (rid, w["seq"], datetime.now(UTC).isoformat(), rec["actor_id"], "Snapshot changed"))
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
            result = reverify(store, state, eff_policy, persist=True)
            store._x(f"RELEASE SAVEPOINT {sp}", ())
            return result
        except Exception:
            store._x(f"ROLLBACK TO SAVEPOINT {sp}", ())
            store._x(f"RELEASE SAVEPOINT {sp}", ())
            raise
