"""Minimal human review for the G02 screens (F03 owner: Hiep -- extend or replace).

Rules enforced server-side, not only hidden in the UI:
  * BLOCKED runs cannot be approved.
  * A superseded run cannot be reviewed; review the latest version.
  * NEEDS_REVIEW: every open finding must be acknowledged and a note given.
  * If a callback checklist exists, every step must be ticked before approval.
  * Reject / request fix need a note.
  * An approval is bound to the context hash it was given for. A new document
    version creates a new run and the old approval no longer applies.
Approving never moves money; it records a decision.
"""

from __future__ import annotations

from typing import Any

from app.repositories.store import RunStore

ACTIONS = {"approve": "approved", "reject": "rejected", "request_fix": "fix_requested"}


class ReviewError(Exception):
    def __init__(self, message: str, code: str = "review_refused"):
        super().__init__(message)
        self.code = code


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


def finding_key(f: dict) -> str:
    return f"{f['rule_id']}|{f.get('subject') or ''}"


def open_findings(state: dict) -> list[dict]:
    d = state.get("decision") or {}
    return [f for f in d.get("findings", []) if f["outcome"] != "pass" and f["severity"] != "info"]


def submit_review(store: RunStore, run_id: str, tenant_id: str, action: str, reviewer: str,
                  note: str | None = None, acknowledged: list[str] | None = None) -> dict[str, Any]:
    state = store.load(run_id, tenant_id)
    if state is None:
        raise ReviewError("run not found", "not_found")
    if action not in ACTIONS:
        raise ReviewError(f"unknown action '{action}'", "bad_action")
    reviewer = (reviewer or "").strip()
    note = (note or "").strip() or None
    acknowledged = acknowledged or []
    if not reviewer:
        raise ReviewError("reviewer name is required", "missing_reviewer")
    if state["status"] == "superseded":
        raise ReviewError("a newer document version exists; review the latest run", "superseded")
    if state["status"] not in ("awaiting_review", "fix_requested"):
        raise ReviewError(f"run is '{state['status']}', not open for review", "not_reviewable")

    decision = effective_decision_status(state)
    if action == "approve":
        if decision == "blocked":
            raise ReviewError("blocked: resolve critical findings and upload a revision first", "blocked")
        if decision == "not_assessed":  # nothing was verified: never approvable (invariant 8)
            raise ReviewError("not assessed: the checks produced no result, so there is nothing to approve",
                              "not_assessed")
        missing = [k for k in (finding_key(f) for f in open_findings(state)) if k not in acknowledged]
        if missing:
            raise ReviewError(f"acknowledge every open finding first: {', '.join(missing)}", "unacknowledged")
        if open_findings(state) and not note:
            raise ReviewError("a note explaining why open findings are acceptable is required", "missing_note")
        steps = state["decision"].get("callback_checklist") or []
        done = store.checklist_state(run_id)
        if steps and not all(done.get(i, {}).get("done") for i in range(len(steps))):
            raise ReviewError("complete the independent verification checklist first", "checklist_open")
    elif not note:
        raise ReviewError("a note is required to reject or request a fix", "missing_note")

    rec = store.add_review(run_id, action, reviewer, note, state["context_hash"], acknowledged)
    store.set_status(run_id, ACTIONS[action])
    store.add_step(run_id, "human_review", True, detail=f"{action} by {reviewer}")
    return rec


def approval_view(store: RunStore, state: dict) -> dict[str, Any]:
    """What the UI needs to decide which buttons to show."""
    reviews = store.reviews(state["run_id"])
    last = reviews[-1] if reviews else None
    open_ = state["status"] in ("awaiting_review", "fix_requested")
    decision = effective_decision_status(state)
    return {
        "can_review": open_,
        "can_approve": open_ and decision not in ("blocked", "not_assessed"),
        "requires_ack": [finding_key(f) for f in open_findings(state)],
        "reviews": reviews,
        "last": last,
        "approval_valid": bool(last and last["action"] == "approve" and state["status"] == "approved"
                               and last["context_hash"] == state.get("context_hash")),
    }
