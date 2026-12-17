"""Human control and approval service (V1 compatible + Scope S2 RBAC/Maker-Checker).

Rules enforced server-side, not only hidden in the UI:
  * AI Agent principals are always forbidden (HTTP 403) and audited.
  * BLOCKED and NOT_ASSESSED runs cannot be approved.
  * A superseded run cannot be reviewed; review the latest version.
  * NEEDS_REVIEW: every open finding must be acknowledged, critical findings cannot be waived,
    callback checklist must be complete, and a note must be given.
  * Reject / request fix require a note.
  * RBAC & amount thresholds (USD via fx_rates_to_usd; unknown currency fails closed to 2-level):
      - ap / controller: cannot approve payments.
      - finance_manager: single-level <= threshold; step 1 above threshold.
      - cfo: unlimited; required for step 2 above threshold with distinct actor_id.
  * Approvals are bound to context_hash; snapshot changes invalidate prior approvals.
  * Trusted data confirmations are restricted to controller only and require reason + evidence.
  * Human feedback is allowed for human roles with can_feedback and forbidden for agents.
Approving never moves money; it records a decision.
"""

from __future__ import annotations

import math
from typing import Any, NoReturn, Optional

from app.core.auth import Principal
from app.core.config import ApprovalPolicyConfig, load_approval_policy
from app.repositories.store import RunStore

ACTIONS = {"approve": "approved", "reject": "rejected", "request_fix": "fix_requested"}
FEEDBACK_VERDICTS = frozenset({"true_positive", "false_positive", "layout_correction"})
_OPEN_REVIEW_STATUSES = ("awaiting_review", "fix_requested", "pending_second_approval")


class ReviewError(ValueError):
    """Validation or state conflict error during human review (HTTP 400/404/409)."""

    def __init__(self, message: str, code: str = "review_refused"):
        super().__init__(message)
        self.code = code


class ReviewForbiddenError(PermissionError):
    """Authorization / RBAC / maker-checker / principal violation (HTTP 403)."""

    def __init__(self, message: str, code: str = "forbidden"):
        super().__init__(message)
        self.code = code


def finding_key(f: dict) -> str:
    return f"{f['rule_id']}|{f.get('subject') or ''}"


def open_findings(state: dict) -> list[dict]:
    d = state.get("decision") or {}
    return [f for f in d.get("findings", []) if f["outcome"] != "pass" and f["severity"] != "info"]


def compute_readiness_status(state: dict) -> str:
    """Return canonical Readiness status: NOT_ASSESSED | NEEDS_REVIEW | BLOCKED | READY."""
    decision = state.get("decision")
    if not isinstance(decision, dict):
        return "NOT_ASSESSED"
    raw = str(decision.get("status") or "").strip().lower()
    if raw in ("ready_for_approval", "ready"):
        return "READY"
    if raw == "needs_review":
        return "NEEDS_REVIEW"
    if raw == "blocked":
        return "BLOCKED"
    return "NOT_ASSESSED"


def compute_statuses(state: dict, *, snapshot_changed: bool = False) -> dict[str, str]:
    """Compute separated readiness_status, execution_status, and approval_status."""
    readiness_status = compute_readiness_status(state)
    raw_status = str(state.get("status") or "").strip().lower()
    has_decision = isinstance(state.get("decision"), dict)

    if raw_status in ("running", "failed", "superseded"):
        execution_status = raw_status
    elif raw_status == "rejected" and not has_decision:
        execution_status = "rejected"
    else:
        execution_status = "completed"

    if execution_status in ("running", "failed", "superseded") or (
        execution_status == "rejected" and not has_decision
    ):
        approval_status = "not_required"
    elif snapshot_changed:
        approval_status = "invalidated_snapshot_changed"
    elif raw_status == "approved":
        approval_status = "approved"
    elif raw_status == "pending_second_approval":
        approval_status = "pending_second_approval"
    elif raw_status == "fix_requested":
        approval_status = "fix_requested"
    elif raw_status == "rejected":
        approval_status = "rejected"
    elif readiness_status == "NOT_ASSESSED":
        approval_status = "not_required"
    else:
        approval_status = "pending"

    return {
        "readiness_status": readiness_status,
        "execution_status": execution_status,
        "approval_status": approval_status,
    }


def _field_val(doc: Any, key: str) -> Any:
    if not isinstance(doc, dict):
        return None
    raw = doc.get(key)
    if isinstance(raw, dict) and "value" in raw:
        return raw.get("value")
    return raw


def _parse_doc_amount_currency(doc: Any, amt_key: str) -> Optional[tuple[Optional[float], Optional[str]]]:
    """Parse (amount, currency) from a single document if amt_key is present."""
    amount_raw = _field_val(doc, amt_key)
    if amount_raw is None:
        return None
    amount: Optional[float] = None
    if not isinstance(amount_raw, bool):
        try:
            parsed = float(amount_raw)
            if math.isfinite(parsed) and parsed >= 0:
                amount = parsed
        except (TypeError, ValueError):
            amount = None
    currency_raw = _field_val(doc, "currency")
    currency: Optional[str] = None
    if currency_raw is not None and str(currency_raw).strip():
        currency = str(currency_raw).strip().upper()
    return amount, currency


def _extract_amount_currency(state: dict) -> tuple[Optional[float], Optional[str]]:
    """Extract (amount, currency) from the same source document (never cross-combine)."""
    ctx = state.get("context") or state.get("payload") or {}
    if not isinstance(ctx, dict):
        return None, None

    for doc_key, amt_key in (("invoice", "total"), ("payment_instruction", "amount"), ("po", "total")):
        parsed = _parse_doc_amount_currency(ctx.get(doc_key), amt_key)
        if parsed is not None:
            return parsed

    return None, None


def _evaluate_amount_usd(
    state: dict,
    policy: ApprovalPolicyConfig,
) -> tuple[Optional[float], Optional[str], bool]:
    """Evaluate max USD amount across invoice and payment_instruction (fallback to po).

    Fails closed (unknown_currency=True) if any present document in invoice/payment_instruction
    (or fallback po) is missing currency, uses an unknown currency, or has an invalid amount.
    """
    ctx = state.get("context") or state.get("payload") or {}
    if not isinstance(ctx, dict):
        return None, None, True

    candidates: list[tuple[Optional[float], Optional[str]]] = []
    for doc_key, amt_key in (("invoice", "total"), ("payment_instruction", "amount")):
        parsed = _parse_doc_amount_currency(ctx.get(doc_key), amt_key)
        if parsed is not None:
            candidates.append(parsed)

    if not candidates:
        po_parsed = _parse_doc_amount_currency(ctx.get("po"), "total")
        if po_parsed is not None:
            candidates.append(po_parsed)

    if not candidates:
        return None, None, True

    max_usd: Optional[float] = None
    max_currency: Optional[str] = None
    for amount, currency in candidates:
        usd_val, is_unknown = _convert_to_usd(amount, currency, policy)
        if is_unknown or usd_val is None:
            return None, currency, True
        if max_usd is None or usd_val > max_usd:
            max_usd = usd_val
            max_currency = currency

    return max_usd, max_currency, False


def _convert_to_usd(
    amount: Optional[float],
    currency: Optional[str],
    policy: ApprovalPolicyConfig,
) -> tuple[Optional[float], bool]:
    """Convert transaction amount to USD. Returns (amount_usd, unknown_currency)."""
    if not currency or currency not in policy.fx_rates_to_usd:
        return None, True
    if amount is None or not math.isfinite(amount) or amount < 0:
        return None, True
    return amount * policy.fx_rates_to_usd[currency], False


def _requires_two_level(
    amount_usd: Optional[float],
    unknown_currency: bool,
    policy: ApprovalPolicyConfig,
) -> bool:
    if unknown_currency:
        return bool(policy.two_level_approval.unknown_currency_requires_two_level)
    if amount_usd is None:
        return True
    return amount_usd > policy.two_level_approval.threshold_usd


def _audit(
    store: RunStore,
    run_id: str,
    tenant_id: str,
    *,
    principal: Optional[Principal],
    event_type: str,
    allowed: bool,
    reason_code: str,
    detail: Optional[dict[str, Any]] = None,
) -> None:
    if store.load(run_id, tenant_id) is None:
        return
    store.add_harness_audit(
        run_id,
        {
            "principal_type": principal.principal_type if principal else "human",
            "role": principal.role if principal else None,
            "actor_id": principal.actor_id if principal else None,
            "event_type": event_type,
            "allowed": allowed,
            "reason_code": reason_code,
            "duration_ms": 0,
            "detail": detail or {},
        },
        tenant_id=tenant_id,
    )


def _deny(
    store: RunStore,
    run_id: str,
    tenant_id: str,
    *,
    principal: Optional[Principal],
    event_type: str,
    reason_code: str,
    message: str,
    detail: Optional[dict[str, Any]] = None,
) -> NoReturn:
    _audit(
        store,
        run_id,
        tenant_id,
        principal=principal,
        event_type=event_type,
        allowed=False,
        reason_code=reason_code,
        detail=detail,
    )
    raise ReviewForbiddenError(message, reason_code)


def _resolve_actor_id(principal: Principal, reviewer: Optional[str] = None) -> str:
    if principal.auth_mode == "strict":
        return (principal.actor_id or "").strip().lower()
    return (principal.actor_id or reviewer or "").strip().lower()


def submit_review(
    store: RunStore,
    run_id: str,
    tenant_id: str,
    action: str,
    reviewer: str,
    note: str | None = None,
    acknowledged: list[str] | None = None,
    principal: Optional[Principal] = None,
    policy: Optional[ApprovalPolicyConfig] = None,
) -> dict[str, Any]:
    if principal is not None and principal.principal_type != "human":
        _deny(
            store,
            run_id,
            tenant_id,
            principal=principal,
            event_type="review_attempt",
            reason_code="agent_forbidden",
            message="AI Agent principal is forbidden from submitting human reviews",
            detail={"action": action},
        )

    state = store.load(run_id, tenant_id)
    if state is None:
        raise ReviewError("run not found", "not_found")
    if action not in ACTIONS:
        raise ReviewError(f"unknown action '{action}'", "bad_action")

    reviewer = (reviewer or "").strip()
    note = (note or "").strip() or None
    acknowledged = acknowledged or []

    enforce_s2 = principal is not None and not principal.legacy_bypass
    role: Optional[str] = None
    role_policy = None
    actor_id = reviewer.lower()

    if enforce_s2:
        assert principal is not None
        policy = policy or load_approval_policy()
        role = (principal.role or "").strip().lower()
        role_policy = policy.roles.get(role)
        if role_policy is None:
            _deny(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="review_attempt",
                reason_code="invalid_role",
                message=f"Role '{principal.role}' is not permitted",
                detail={"action": action, "role": principal.role},
            )

        actor_id = _resolve_actor_id(principal, reviewer)
        if not actor_id:
            _deny(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="review_attempt",
                reason_code="missing_actor_id",
                message="actor_id is required",
                detail={"action": action, "role": role},
            )

        if action == "approve" and not role_policy.can_approve:
            _deny(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="review_attempt",
                reason_code="role_cannot_approve",
                message=f"Role '{role}' is not allowed to approve payments",
                detail={"action": action, "role": role},
            )
        if action == "request_fix" and not role_policy.can_request_fix:
            _deny(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="review_attempt",
                reason_code="role_cannot_request_fix",
                message=f"Role '{role}' is not allowed to request fix",
                detail={"action": action, "role": role},
            )
        if action == "reject" and not role_policy.can_reject:
            _deny(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="review_attempt",
                reason_code="role_cannot_reject",
                message=f"Role '{role}' is not allowed to reject",
                detail={"action": action, "role": role},
            )
        if not reviewer and principal.auth_mode == "strict":
            reviewer = actor_id

    if not reviewer:
        raise ReviewError("reviewer name is required", "missing_reviewer")

    current_hash = state.get("context_hash") or ""
    invalidated = store.invalidate_approval_steps(
        run_id, tenant_id, except_context_hash=current_hash
    )
    if invalidated > 0:
        _audit(
            store,
            run_id,
            tenant_id,
            principal=principal,
            event_type="approval_invalidated",
            allowed=True,
            reason_code="snapshot_changed",
            detail={"invalidated_steps": invalidated, "context_hash": current_hash},
        )
        if state["status"] in ("approved", "pending_second_approval"):
            state["status"] = "awaiting_review"
            store.set_status(run_id, "awaiting_review")
    elif state["status"] == "approved":
        reviews = store.reviews(run_id)
        last_approve = next((r for r in reversed(reviews) if r["action"] == "approve"), None)
        if last_approve and last_approve.get("context_hash") != current_hash:
            _audit(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="approval_invalidated",
                allowed=True,
                reason_code="snapshot_changed",
                detail={"invalidated_steps": 0, "context_hash": current_hash},
            )
            state["status"] = "awaiting_review"
            store.set_status(run_id, "awaiting_review")

    if state["status"] == "superseded":
        raise ReviewError("a newer document version exists; review the latest run", "superseded")
    if state["status"] not in _OPEN_REVIEW_STATUSES:
        raise ReviewError(f"run is '{state['status']}', not open for review", "not_reviewable")

    readiness = compute_readiness_status(state)
    if action == "approve":
        if readiness == "NOT_ASSESSED":
            raise ReviewError(
                "not_assessed: mandatory verification must complete before approval",
                "not_assessed",
            )
        if readiness == "BLOCKED":
            raise ReviewError(
                "blocked: resolve critical findings and upload a revision first",
                "blocked",
            )
        opens = open_findings(state)
        if any(str(f.get("severity") or "").lower() == "critical" for f in opens):
            raise ReviewError("critical findings cannot be waived or approved", "critical_finding_open")
        missing = [k for k in (finding_key(f) for f in opens) if k not in acknowledged]
        if missing:
            raise ReviewError(
                f"acknowledge every open finding first: {', '.join(missing)}",
                "unacknowledged",
            )
        if (opens or readiness == "NEEDS_REVIEW") and not note:
            raise ReviewError(
                "a note explaining why open findings are acceptable is required",
                "missing_note",
            )
        steps = (state.get("decision") or {}).get("callback_checklist") or []
        done = store.checklist_state(run_id)
        if steps and not all(done.get(i, {}).get("done") for i in range(len(steps))):
            raise ReviewError("complete the independent verification checklist first", "checklist_open")
    elif not note:
        raise ReviewError("a note is required to reject or request a fix", "missing_note")

    if action != "approve":
        store.invalidate_approval_steps(run_id, tenant_id)
        rec = store.add_review(run_id, action, reviewer, note, current_hash, acknowledged)
        store.set_status(run_id, ACTIONS[action])
        store.add_step(run_id, "human_review", True, detail=f"{action} by {reviewer}")
        if enforce_s2:
            _audit(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="review_decision",
                allowed=True,
                reason_code=action,
                detail={"action": action, "context_hash": current_hash},
            )
        return rec

    if not enforce_s2:
        rec = store.add_review(run_id, action, reviewer, note, current_hash, acknowledged)
        store.set_status(run_id, ACTIONS[action])
        store.add_step(run_id, "human_review", True, detail=f"{action} by {reviewer}")
        return rec

    assert policy is not None and role_policy is not None and role is not None
    amount_usd, currency, unknown_currency = _evaluate_amount_usd(state, policy)
    two_level = _requires_two_level(amount_usd, unknown_currency, policy)
    if (
        not two_level
        and role_policy.max_single_approval_usd is not None
        and (amount_usd is None or amount_usd > role_policy.max_single_approval_usd)
    ):
        if role_policy.can_step1_above_limit:
            two_level = True
        else:
            _deny(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="approval_attempt",
                reason_code="amount_limit_exceeded",
                message=f"Role '{role}' single approval limit exceeded",
                detail={"amount_usd": amount_usd, "limit_usd": role_policy.max_single_approval_usd},
            )

    active_steps = store.list_approval_steps(
        run_id, tenant_id, active_only=True, context_hash=current_hash
    )

    if not two_level:
        step = store.add_approval_step(
            run_id,
            tenant_id=tenant_id,
            step_no=1,
            actor_id=actor_id,
            role=role,
            reviewer=reviewer,
            context_hash=current_hash,
            decision="approve",
            note=note,
        )
        rec = store.add_review(run_id, "approve", reviewer, note, current_hash, acknowledged)
        store.set_status(run_id, "approved")
        store.add_step(run_id, "human_review", True, detail=f"approve by {reviewer} ({role})")
        _audit(
            store,
            run_id,
            tenant_id,
            principal=principal,
            event_type="approval_decision",
            allowed=True,
            reason_code="approved_single_level",
            detail={"step_no": 1, "amount_usd": amount_usd, "currency": currency, "context_hash": current_hash},
        )
        return {
            **rec,
            "approval_status": "approved",
            "step_no": 1,
            "requires_two_level": False,
            "amount_usd": amount_usd,
            "actor_id": actor_id,
            "role": role,
            "approval_step": step,
        }

    if not active_steps:
        if not role_policy.can_step1_above_limit:
            _deny(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="approval_attempt",
                reason_code="role_cannot_step1",
                message=f"Role '{role}' cannot perform step-1 approval above threshold",
                detail={"role": role, "amount_usd": amount_usd, "unknown_currency": unknown_currency},
            )
        step1 = store.add_approval_step(
            run_id,
            tenant_id=tenant_id,
            step_no=1,
            actor_id=actor_id,
            role=role,
            reviewer=reviewer,
            context_hash=current_hash,
            decision="approve",
            note=note,
        )
        rec = store.add_review(run_id, "approve", reviewer, note, current_hash, acknowledged)
        store.set_status(run_id, "pending_second_approval")
        store.add_step(run_id, "human_review", True, detail=f"approve step 1/2 by {reviewer} ({role})")
        _audit(
            store,
            run_id,
            tenant_id,
            principal=principal,
            event_type="approval_step1",
            allowed=True,
            reason_code="pending_second_approval",
            detail={
                "step_no": 1,
                "amount_usd": amount_usd,
                "currency": currency,
                "unknown_currency": unknown_currency,
                "context_hash": current_hash,
            },
        )
        return {
            **rec,
            "approval_status": "pending_second_approval",
            "step_no": 1,
            "requires_two_level": True,
            "amount_usd": amount_usd,
            "actor_id": actor_id,
            "role": role,
            "approval_step": step1,
        }

    if len(active_steps) >= 2:
        raise ReviewError("run is already fully approved", "not_reviewable")

    step1 = active_steps[0]
    required_step2_roles = [r.strip().lower() for r in policy.two_level_approval.step2_required_roles]
    if role not in required_step2_roles or not role_policy.can_step2:
        _deny(
            store,
            run_id,
            tenant_id,
            principal=principal,
            event_type="approval_step2_attempt",
            reason_code="step2_role_required",
            message=f"Second-level approval requires one of {required_step2_roles} (got '{role}')",
            detail={"role": role, "required_roles": required_step2_roles},
        )

    step1_actor = str(step1["actor_id"]).strip().lower()
    if policy.two_level_approval.require_distinct_actor and actor_id == step1_actor:
        _deny(
            store,
            run_id,
            tenant_id,
            principal=principal,
            event_type="approval_step2_attempt",
            reason_code="maker_checker_same_actor",
            message="Second-level approver must be a different actor from step-1 approver",
            detail={"actor_id": actor_id, "step1_actor_id": step1_actor},
        )

    step2 = store.add_approval_step(
        run_id,
        tenant_id=tenant_id,
        step_no=2,
        actor_id=actor_id,
        role=role,
        reviewer=reviewer,
        context_hash=current_hash,
        decision="approve",
        note=note,
    )
    rec = store.add_review(run_id, "approve", reviewer, note, current_hash, acknowledged)
    store.set_status(run_id, "approved")
    store.add_step(run_id, "human_review", True, detail=f"approve step 2/2 by {reviewer} ({role})")
    _audit(
        store,
        run_id,
        tenant_id,
        principal=principal,
        event_type="approval_step2",
        allowed=True,
        reason_code="approved_two_level",
        detail={
            "step_no": 2,
            "amount_usd": amount_usd,
            "currency": currency,
            "unknown_currency": unknown_currency,
            "context_hash": current_hash,
        },
    )
    return {
        **rec,
        "approval_status": "approved",
        "step_no": 2,
        "requires_two_level": True,
        "amount_usd": amount_usd,
        "actor_id": actor_id,
        "role": role,
        "approval_step": step2,
    }


def confirm_trusted_data(
    store: RunStore,
    run_id: str,
    tenant_id: str,
    principal: Principal,
    field_name: str,
    reason: str,
    evidence_ref: Optional[str] = None,
    policy: Optional[ApprovalPolicyConfig] = None,
    *,
    evidence: Optional[dict[str, Any]] = None,
    reviewer: Optional[str] = None,
    supplier_id: Optional[str] = None,
) -> dict[str, Any]:
    """Record a controller-only confirmation of trusted supplier/payment data."""
    if principal is None or principal.principal_type != "human":
        _deny(
            store,
            run_id,
            tenant_id,
            principal=principal,
            event_type="confirm_trusted_data",
            reason_code="agent_forbidden",
            message="AI Agent principal is forbidden from confirming trusted data",
            detail={"field_name": field_name},
        )

    policy = policy or load_approval_policy()
    role = (principal.role or "").strip().lower()
    role_policy = policy.roles.get(role)
    if role_policy is None or not role_policy.can_confirm_trusted_data:
        _deny(
            store,
            run_id,
            tenant_id,
            principal=principal,
            event_type="confirm_trusted_data",
            reason_code="controller_role_required",
            message=f"Role '{role}' is not allowed to confirm trusted data; controller required",
            detail={"role": role, "field_name": field_name},
        )

    state = store.load(run_id, tenant_id)
    if state is None:
        raise ReviewError("run not found", "not_found")

    clean_field = (field_name or "").strip()
    clean_reason = (reason or "").strip()
    clean_ref = (evidence_ref or "").strip() or None
    if not clean_field:
        raise ReviewError("field_name is required", "missing_field_name")
    if not clean_reason:
        raise ReviewError("reason is required to confirm trusted data", "missing_reason")
    if not clean_ref and not (isinstance(evidence, dict) and bool(evidence)):
        raise ReviewError(
            "evidence_ref or non-empty evidence is required to confirm trusted data",
            "missing_evidence",
        )

    actor_id = _resolve_actor_id(principal, reviewer)
    if not actor_id:
        _deny(
            store,
            run_id,
            tenant_id,
            principal=principal,
            event_type="confirm_trusted_data",
            reason_code="missing_actor_id",
            message="actor_id is required",
            detail={"field_name": clean_field},
        )

    ctx = state.get("context") or state.get("payload") or {}
    sup_id = supplier_id or (ctx.get("supplier_id") if isinstance(ctx, dict) else None)
    current_hash = state.get("context_hash") or ""
    display_reviewer = (reviewer or "").strip() or actor_id

    rec = store.add_trusted_confirmation(
        run_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        role=role,
        field_name=clean_field,
        reason=clean_reason,
        context_hash=current_hash,
        evidence_ref=clean_ref,
        evidence=evidence,
        reviewer=display_reviewer,
        supplier_id=sup_id,
    )
    _audit(
        store,
        run_id,
        tenant_id,
        principal=principal,
        event_type="confirm_trusted_data",
        allowed=True,
        reason_code="trusted_data_confirmed",
        detail={
            "field_name": clean_field,
            "supplier_id": sup_id,
            "evidence_ref": clean_ref,
            "context_hash": current_hash,
        },
    )
    store.add_step(
        run_id,
        "trusted_confirmation",
        True,
        detail=f"{clean_field} confirmed by {display_reviewer} ({role})",
    )
    return rec


def submit_feedback(
    store: RunStore,
    run_id: str,
    tenant_id: str,
    principal: Principal,
    finding_id: str,
    verdict: str,
    note: Optional[str] = None,
    *,
    policy: Optional[ApprovalPolicyConfig] = None,
    reviewer: Optional[str] = None,
) -> dict[str, Any]:
    """Record human feedback on a finding (forbidden for AI Agent principals)."""
    if principal is None or principal.principal_type != "human":
        _deny(
            store,
            run_id,
            tenant_id,
            principal=principal,
            event_type="submit_feedback",
            reason_code="agent_forbidden",
            message="AI Agent principal is forbidden from submitting human feedback",
            detail={"finding_id": finding_id, "verdict": verdict},
        )

    if not principal.legacy_bypass:
        effective_policy = policy or load_approval_policy()
        role = (principal.role or "").strip().lower()
        rp = effective_policy.roles.get(role)
        if rp is None or not rp.can_feedback:
            _deny(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="submit_feedback",
                reason_code="role_cannot_feedback",
                message=f"Role '{role}' is not allowed to submit feedback",
                detail={"role": role, "finding_id": finding_id},
            )
        actor_id = _resolve_actor_id(principal, reviewer)
        if not actor_id:
            _deny(
                store,
                run_id,
                tenant_id,
                principal=principal,
                event_type="submit_feedback",
                reason_code="missing_actor_id",
                message="actor_id is required",
                detail={"role": role, "finding_id": finding_id},
            )
    else:
        role = (principal.role or "human").strip().lower()
        actor_id = _resolve_actor_id(principal, reviewer) or "legacy-reviewer"

    state = store.load(run_id, tenant_id)
    if state is None:
        raise ReviewError("run not found", "not_found")

    clean_finding = (finding_id or "").strip()
    clean_verdict = (verdict or "").strip().lower()
    if not clean_finding:
        raise ReviewError("finding_id is required", "missing_finding_id")
    if clean_verdict not in FEEDBACK_VERDICTS:
        raise ReviewError(
            f"invalid verdict '{verdict}'; expected one of {sorted(FEEDBACK_VERDICTS)}",
            "invalid_verdict",
        )

    clean_note = (note or "").strip() or None
    current_hash = state.get("context_hash") or ""
    display_reviewer = (reviewer or "").strip() or actor_id

    rec = store.add_review_feedback(
        run_id,
        tenant_id=tenant_id,
        finding_id=clean_finding,
        verdict=clean_verdict,
        actor_id=actor_id,
        role=role,
        context_hash=current_hash,
        note=clean_note,
        reviewer=display_reviewer,
    )
    _audit(
        store,
        run_id,
        tenant_id,
        principal=principal,
        event_type="submit_feedback",
        allowed=True,
        reason_code="feedback_recorded",
        detail={"finding_id": clean_finding, "verdict": clean_verdict, "context_hash": current_hash},
    )
    return rec


def approval_view(
    store: RunStore,
    state: dict,
    principal: Optional[Principal] = None,
    policy: Optional[ApprovalPolicyConfig] = None,
) -> dict[str, Any]:
    """Read-only view for UI to decide which buttons and separated statuses to show."""
    run_id = state["run_id"]
    tenant_id = state.get("tenant_id")
    current_hash = state.get("context_hash") or ""
    reviews = store.reviews(run_id)
    last = reviews[-1] if reviews else None

    all_steps: list[dict[str, Any]] = []
    active_steps: list[dict[str, Any]] = []
    has_stale_step = False
    if isinstance(tenant_id, str) and tenant_id.strip() and store.load(run_id, tenant_id) is not None:
        all_steps = store.list_approval_steps(run_id, tenant_id)
        active_steps = [
            s for s in all_steps if s["status"] == "active" and s["context_hash"] == current_hash
        ]
        has_stale_step = any(s["context_hash"] != current_hash for s in all_steps)

    has_stale_approve_review = any(
        r["action"] == "approve" and (r.get("context_hash") or "") != current_hash for r in reviews
    )
    has_current_approve_review = any(
        r["action"] == "approve" and (r.get("context_hash") or "") == current_hash for r in reviews
    )
    has_current_progress = bool(active_steps) or (
        state["status"] == "approved" and has_current_approve_review
    )
    snapshot_changed = bool(
        (has_stale_step or has_stale_approve_review) and not has_current_progress
    )

    statuses = compute_statuses(state, snapshot_changed=snapshot_changed)
    readiness = statuses["readiness_status"]
    opens = open_findings(state)
    has_critical_open = any(str(f.get("severity") or "").lower() == "critical" for f in opens)

    open_ = state["status"] in _OPEN_REVIEW_STATUSES or (
        snapshot_changed and state["status"] == "approved"
    )
    can_approve = open_ and readiness not in ("BLOCKED", "NOT_ASSESSED") and not has_critical_open
    block_reason: Optional[str] = None
    if not open_:
        block_reason = "superseded" if state["status"] == "superseded" else "not_reviewable"
    elif readiness == "BLOCKED":
        block_reason = "blocked"
    elif readiness == "NOT_ASSESSED":
        block_reason = "not_assessed"
    elif has_critical_open:
        block_reason = "critical_finding_open"

    effective_policy = policy or load_approval_policy()
    amount_usd, currency, unknown_currency = _evaluate_amount_usd(state, effective_policy)
    requires_two_level = _requires_two_level(amount_usd, unknown_currency, effective_policy)

    if can_approve and principal is not None:
        if principal.principal_type != "human":
            can_approve = False
            block_reason = "agent_forbidden"
        elif not principal.legacy_bypass:
            role = (principal.role or "").strip().lower()
            rp = effective_policy.roles.get(role)
            if rp is None or not rp.can_approve:
                can_approve = False
                block_reason = "role_cannot_approve"
            elif requires_two_level and not active_steps:
                if not rp.can_step1_above_limit:
                    can_approve = False
                    block_reason = "role_cannot_step1"
            elif requires_two_level and len(active_steps) == 1:
                req_roles = [
                    r.strip().lower()
                    for r in effective_policy.two_level_approval.step2_required_roles
                ]
                actor_id = _resolve_actor_id(principal)
                if role not in req_roles or not rp.can_step2:
                    can_approve = False
                    block_reason = "step2_role_required"
                elif (
                    effective_policy.two_level_approval.require_distinct_actor
                    and actor_id
                    and actor_id == str(active_steps[0]["actor_id"]).strip().lower()
                ):
                    can_approve = False
                    block_reason = "maker_checker_same_actor"
            elif (
                not requires_two_level
                and rp.max_single_approval_usd is not None
                and (amount_usd is None or amount_usd > rp.max_single_approval_usd)
                and not rp.can_step1_above_limit
            ):
                can_approve = False
                block_reason = "amount_limit_exceeded"

    approval_valid = bool(
        last
        and last["action"] == "approve"
        and state["status"] == "approved"
        and (last.get("context_hash") or "") == current_hash
        and not snapshot_changed
    )

    return {
        "can_review": open_,
        "can_approve": can_approve,
        "block_reason": block_reason,
        "requires_ack": [finding_key(f) for f in opens],
        "reviews": reviews,
        "last": last,
        "approval_valid": approval_valid,
        "snapshot_changed": snapshot_changed,
        "approval_steps": all_steps,
        "active_approval_steps": active_steps,
        "requires_two_level": requires_two_level,
        "amount_usd": amount_usd,
        "currency": currency,
        "unknown_currency": unknown_currency,
        **statuses,
    }
