"""Route every V2 Agent tool call through AgentHarness.execute_tool (S2-02/03/06).

The S3 loop (agents/runtime/agent_loop.py) takes a ``dispatch(name, args) -> ToolResult``.
``harnessed_dispatch`` builds that function so each call passes, in this order:
skill allowlist (S3 registry) -> principal/forbidden-action/side-effect policy -> tool-call
budget + repeated-call breaker -> timeout -> output guardrail -> redacted audit row
(tenant, run, tool, allowed, reason). A tripped tool budget sets ``budget.forced`` so the
loop ends with BUDGET_EXHAUSTED; it never raises into the loop and never changes readiness.

Wiring (S3, agents/runtime/service.py):
    session = harness.start_session(run_id=..., tenant_id=..., store=store)
    dispatch = harnessed_dispatch(harness, session, TOOLS, allowlist, ws, budget, skill_ids)
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any, Callable

from app.harness.budget import BudgetCounter
from app.harness.orchestrator import AgentHarness, HarnessSession
from app.harness.protocols import (
    BudgetExceededError,
    CircuitBreakerError,
    ERROR_CATEGORY_BUDGET_EXCEEDED,
    ERROR_CATEGORY_INVALID_REFERENCE,
    ERROR_CATEGORY_PERMISSION_DENIED,
    ERROR_CATEGORY_STALE_SNAPSHOT,
    ERROR_CATEGORY_TOOL_ERROR,
    HarnessError,
    InvalidReferenceError,
    PermissionDeniedError,
    StaleSnapshotError,
    ToolSpec as HarnessToolSpec,
    format_structured_error,
)
from app.policies.readiness import OBLIGATIONS
from app.policies.rule_refs import RuleRefError, looks_like_rule_code, reported_rules, resolve_citation
from app.tools.registry.registry import ToolRegistry, ToolResult

_SIDE_EFFECT = {"read": "read", "control": "draft"}  # S3 control tools only record facts/tasks/drafts
_TASK_RUNTIME_KEYS = frozenset({"task_id", "skill_id", "status"})
_REMEDIATION_BY_CATEGORY = {
    ERROR_CATEGORY_PERMISSION_DENIED: (
        "Do not call forbidden or out-of-scope tools; activate an eligible skill or request human action."
    ),
    ERROR_CATEGORY_INVALID_REFERENCE: (
        "Inspect read_ledger, documents, or emails for this run and retry with valid references and schema arguments."
    ),
    ERROR_CATEGORY_STALE_SNAPSHOT: (
        "Stop modifying proposals for this snapshot and re-evaluate the run on the latest server snapshot."
    ),
    ERROR_CATEGORY_BUDGET_EXCEEDED: (
        "Stop issuing tool calls; summarize current findings for human review."
    ),
    ERROR_CATEGORY_TOOL_ERROR: (
        "Check tool inputs or report the failure for human review."
    ),
}


def _task_dedup_key(args: dict[str, Any]) -> str:
    """Canonical key for deduplicating identical create_task proposals within a run/session."""
    normalized: dict[str, Any] = {
        "owner_role": str(args.get("owner_role") or "").strip().lower(),
        "title": " ".join(str(args.get("title") or "").strip().lower().split()),
        "closes": str(args.get("closes") or "").strip().upper(),
        "evidence_refs": sorted(str(r).strip() for r in (args.get("evidence_refs") or [])),
        "callback_phone": re.sub(r"\D", "", str(args.get("callback_phone") or "")),
    }
    for k, v in args.items():
        if k not in normalized and k not in _TASK_RUNTIME_KEYS:
            normalized[k] = v
    return hashlib.sha256(
        json.dumps(normalized, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def _server_ledger_context(ctx: Any, session: HarnessSession) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Read in-memory workspace state and latest server store state for this session (never cross-tenant)."""
    ws_state = getattr(ctx, "state", None) if ctx is not None else None
    ws_state = ws_state if isinstance(ws_state, dict) else None
    store = getattr(session.audit, "_store", None)
    latest: dict[str, Any] | None = None
    if store is not None and session.run_id and session.audit.tenant_id and hasattr(store, "load"):
        try:
            loaded = store.load(session.run_id, session.audit.tenant_id)
            if isinstance(loaded, dict):
                latest = loaded
        except Exception:  # noqa: BLE001
            latest = None
    return ws_state, latest


def _check_scope_and_snapshot(ctx: Any, session: HarnessSession, call_args: dict[str, Any]) -> dict[str, Any] | None:
    """Enforce tenant/run scope isolation and server-read snapshot freshness before tool execution."""
    execution = getattr(ctx, "exec_ctx", None) if ctx is not None else None
    ws_state, latest = _server_ledger_context(ctx, session)

    if {"tenant_id", "run_id"} & call_args.keys():
        raise PermissionDeniedError(
            "scope_denied",
            "Tool scope must match the harness session",
            detail={"category": ERROR_CATEGORY_PERMISSION_DENIED},
        )
    if execution is not None and (
        (session.audit.tenant_id is not None and execution.tenant_id != session.audit.tenant_id)
        or (session.run_id is not None and execution.run_id != session.run_id)
    ):
        raise PermissionDeniedError(
            "scope_denied",
            "Tool scope must match the harness session",
            detail={"category": ERROR_CATEGORY_PERMISSION_DENIED},
        )
    if ws_state is not None:
        st_tenant = ws_state.get("tenant_id")
        st_run = ws_state.get("run_id")
        if (session.audit.tenant_id is not None and st_tenant is not None and st_tenant != session.audit.tenant_id) or (
            session.run_id is not None and st_run is not None and st_run != session.run_id
        ):
            raise PermissionDeniedError(
                "scope_denied",
                "Tool scope must match the harness session",
                detail={"category": ERROR_CATEGORY_PERMISSION_DENIED},
            )

    # Snapshot freshness check against server-read state/store
    expected_snapshot = getattr(execution, "snapshot", None) if execution is not None else None
    state_snapshot = ws_state.get("context_hash") if ws_state is not None else None
    latest_snapshot = latest.get("context_hash") if latest is not None else None

    if expected_snapshot and state_snapshot and expected_snapshot != state_snapshot:
        raise StaleSnapshotError(
            "stale_snapshot",
            "Execution snapshot does not match current run snapshot",
            detail={"category": ERROR_CATEGORY_STALE_SNAPSHOT},
        )
    if expected_snapshot and latest_snapshot and expected_snapshot != latest_snapshot:
        raise StaleSnapshotError(
            "stale_snapshot",
            "Execution snapshot is stale compared to the latest server snapshot",
            detail={"category": ERROR_CATEGORY_STALE_SNAPSHOT},
        )
    if state_snapshot and latest_snapshot and state_snapshot != latest_snapshot:
        raise StaleSnapshotError(
            "stale_snapshot",
            "Workspace snapshot is stale compared to the latest server snapshot",
            detail={"category": ERROR_CATEGORY_STALE_SNAPSHOT},
        )

    authoritative = latest or ws_state
    if authoritative is not None:
        pg = authoritative.get("policy_gate")
        cur_hash = authoritative.get("context_hash")
        if isinstance(pg, dict) and pg.get("state_context_hash") and cur_hash and pg["state_context_hash"] != cur_hash:
            raise StaleSnapshotError(
                "stale_snapshot",
                "Stored Policy Gate snapshot does not match the latest server snapshot",
                detail={"category": ERROR_CATEGORY_STALE_SNAPSHOT},
            )
        payload = authoritative.get("payload")
        sc = payload.get("_server_context") if isinstance(payload, dict) else None
        if isinstance(sc, dict) and sc.get("stale") is True:
            raise StaleSnapshotError(
                "stale_snapshot",
                "Server context is marked stale; re-evaluate before recording actions",
                detail={"category": ERROR_CATEGORY_STALE_SNAPSHOT},
            )
    return authoritative


def _collect_ledger_refs(state: dict[str, Any] | None) -> tuple[set[str], set[str]]:
    """Extract known rule_ids and obligation_ids from server-read S4 ledger / decision."""
    known_rules: set[str] = set()
    known_obligations: set[str] = set()
    if not isinstance(state, dict):
        return known_rules, known_obligations
    pg = state.get("policy_gate")
    if isinstance(pg, dict):
        rules_map = pg.get("rules")
        if isinstance(rules_map, dict):
            for obl_id, rule_list in rules_map.items():
                known_obligations.add(str(obl_id))
                for r in rule_list or []:
                    if isinstance(r, dict) and r.get("rule_id"):
                        known_rules.add(str(r["rule_id"]))
        obls = pg.get("obligations")
        if isinstance(obls, dict):
            for obl_id, entry in obls.items():
                known_obligations.add(str(obl_id))
                if isinstance(entry, dict):
                    for f in entry.get("open") or []:
                        if isinstance(f, dict) and f.get("rule_id"):
                            known_rules.add(str(f["rule_id"]))
    decision = state.get("decision")
    if isinstance(decision, dict):
        for f in decision.get("findings") or []:
            if isinstance(f, dict) and f.get("rule_id"):
                known_rules.add(str(f["rule_id"]))
    if known_rules or isinstance(pg, dict):
        known_obligations.update(OBLIGATIONS)
    return known_rules, known_obligations


def _validate_control_references(
    name: str,
    call_args: dict[str, Any],
    ctx: Any,
    authoritative_state: dict[str, Any] | None,
) -> None:
    """Validate evidence_refs, source_ref, and closes against this run's server-read workspace & ledger."""
    if ctx is None or not hasattr(ctx, "known_doc_ids"):
        return
    auth_state = authoritative_state or getattr(ctx, "state", None)
    known_docs: set[str] = set(ctx.known_doc_ids() or set())
    known_rules, known_obligations = _collect_ledger_refs(auth_state)
    execution = getattr(ctx, "exec_ctx", None)
    if execution is not None and getattr(execution, "open_obligations", None):
        known_obligations.update(str(o) for o in execution.open_obligations)

    def _is_valid_evidence_ref(ref: str) -> bool:
        if ref in known_docs:
            return True
        if looks_like_rule_code(ref) and isinstance(auth_state, dict):
            try:
                resolve_citation(ref, auth_state)
                return True
            except RuleRefError:
                return False
        return False

    if name in ("create_task", "draft_request", "finish") and "evidence_refs" in call_args:
        refs = call_args.get("evidence_refs")
        if not isinstance(refs, list) or not refs:
            raise InvalidReferenceError(
                "invalid_reference",
                "At least one valid evidence reference from this run is required",
                detail={"category": ERROR_CATEGORY_INVALID_REFERENCE, "tool": name},
            )
        for raw_ref in refs:
            ref = str(raw_ref).strip()
            if not ref:
                raise InvalidReferenceError(
                    "invalid_reference",
                    "Evidence reference cannot be empty",
                    detail={"category": ERROR_CATEGORY_INVALID_REFERENCE, "tool": name},
                )
            if _is_valid_evidence_ref(ref):
                continue
            # Do not echo unknown/foreign ref values so cross-tenant IDs are never confirmed or leaked
            raise InvalidReferenceError(
                "invalid_reference",
                "One or more evidence references do not exist as valid findings, documents, or emails in this run",
                detail={"category": ERROR_CATEGORY_INVALID_REFERENCE, "tool": name},
            )

    if name == "propose_fact" and "source_ref" in call_args:
        ref = str(call_args.get("source_ref") or "").strip()
        if not ref or not _is_valid_evidence_ref(ref):
            raise InvalidReferenceError(
                "invalid_reference",
                "Fact 'source_ref' must reference an existing document, email, or finding rule from this run's ledger",
                detail={"category": ERROR_CATEGORY_INVALID_REFERENCE, "tool": name},
            )

    if name == "create_task" and "closes" in call_args and (known_obligations or known_rules):
        closes = str(call_args.get("closes") or "").strip()
        closes_ok = bool(closes) and (closes in known_obligations or _is_valid_evidence_ref(closes))
        if not closes_ok:
            raise InvalidReferenceError(
                "invalid_reference",
                "Task target 'closes' must reference a known obligation or finding rule from this run's ledger",
                detail={"category": ERROR_CATEGORY_INVALID_REFERENCE, "tool": name},
            )


def _classify_registry_failure(name: str, res: ToolResult, skill_ids: list[str] | None) -> HarnessError:
    """Map registry/tool failures into the 4 canonical Harness error categories."""
    err_text = (res.error or "").strip()
    lower = err_text.lower()

    if lower.startswith("bad arguments:"):
        return InvalidReferenceError(
            "invalid_reference",
            err_text,
            detail={"category": ERROR_CATEGORY_INVALID_REFERENCE, "tool": name},
        )
    if (
        "unknown evidence reference" in lower
        or "at least one evidence reference is required" in lower
        or "is not proposable" in lower
    ):
        # Sanitize to avoid reflecting unknown/cross-tenant identifiers
        safe_msg = (
            "One or more evidence references do not exist in the current run's documents, emails, or ledger"
            if "unknown evidence reference" in lower
            else err_text.replace("denied by policy: ", "", 1)
        )
        return InvalidReferenceError(
            "invalid_reference",
            safe_msg,
            detail={"category": ERROR_CATEGORY_INVALID_REFERENCE, "tool": name},
        )
    if "is not allowed for the active skills" in lower or "is not eligible for the open obligations" in lower:
        return PermissionDeniedError(
            "skill_allowlist_denied",
            err_text,
            detail={"category": ERROR_CATEGORY_PERMISSION_DENIED, "tool": name, "skills": skill_ids or []},
        )
    return PermissionDeniedError(
        "permission_denied",
        err_text or "denied",
        detail={"category": ERROR_CATEGORY_PERMISSION_DENIED, "tool": name, "skills": skill_ids or []},
    )


def _category_for_error(err: HarnessError) -> tuple[str, str, bool]:
    """Return (error_code, category, retryable) for any HarnessError."""
    if isinstance(err, InvalidReferenceError):
        return err.code or "invalid_reference", ERROR_CATEGORY_INVALID_REFERENCE, True
    if isinstance(err, StaleSnapshotError):
        return err.code or "stale_snapshot", ERROR_CATEGORY_STALE_SNAPSHOT, False
    if isinstance(err, (BudgetExceededError, CircuitBreakerError)):
        return "budget_exceeded", ERROR_CATEGORY_BUDGET_EXCEEDED, False
    if isinstance(err, PermissionDeniedError):
        return err.code or "permission_denied", ERROR_CATEGORY_PERMISSION_DENIED, False
    return err.code or "tool_error", ERROR_CATEGORY_TOOL_ERROR, False


def harnessed_dispatch(
    harness: AgentHarness,
    session: HarnessSession,
    registry: ToolRegistry,
    allowlist: set[str],
    ctx: Any,
    budget: BudgetCounter,
    skill_ids: list[str] | None = None,
) -> Callable[[str, dict], ToolResult]:
    budget.ledger = session.budget
    budget.limits.max_steps = min(budget.limits.max_steps, session.budget.config.max_steps)
    budget.limits.max_seconds = min(budget.limits.max_seconds, session.budget.config.max_wall_time_sec)

    seen_tasks: dict[str, dict[str, Any]] = {}
    if ctx is not None and isinstance(getattr(ctx, "tasks", None), list):
        for existing in ctx.tasks:
            if isinstance(existing, dict) and existing.get("task_id"):
                seen_tasks[_task_dedup_key(existing)] = {"recorded": existing["task_id"]}

    def attempt(name: str, args: dict) -> ToolResult:
        holder: dict[str, ToolResult] = {}

        def run(**call_args: Any) -> Any:
            authoritative = _check_scope_and_snapshot(ctx, session, call_args)

            # Enforce allowlist before reference checks so disallowed tools stay skill_allowlist_denied
            if name in registry.tools and name not in allowlist:
                raise PermissionDeniedError(
                    "skill_allowlist_denied",
                    f"tool '{name}' is not allowed for the active skills",
                    detail={"category": ERROR_CATEGORY_PERMISSION_DENIED, "tool": name, "skills": skill_ids or []},
                )

            _validate_control_references(name, call_args, ctx, authoritative)

            if name == "create_task":
                dedup_key = _task_dedup_key(call_args)
                if dedup_key in seen_tasks:
                    dup_out = {**seen_tasks[dedup_key], "deduplicated": True}
                    holder["res"] = ToolResult(True, output=dup_out, ms=0, progress_key=f"dedup:{dedup_key}")
                    session.audit.record(
                        event_type="tool_deduplicated",
                        principal_type=session.principal_type,
                        role=session.role,
                        actor_id=session.actor_id,
                        tool_name=name,
                        allowed=True,
                        reason_code="duplicate_task_suppressed",
                        detail={"recorded": dup_out.get("recorded")},
                    )
                    return dup_out

            res = registry.execute(name, call_args, allowlist, ctx)
            holder["res"] = res
            if res.denied or (res.error or "").startswith("bad arguments:"):
                raise _classify_registry_failure(name, res, skill_ids)
            if res.ok and name == "create_task" and isinstance(res.output, dict):
                seen_tasks[_task_dedup_key(call_args)] = dict(res.output)
            return res.output if res.ok else {"error": res.error}

        s3 = registry.tools.get(name)
        spec = HarnessToolSpec(
            name=name,
            action_category=name,
            side_effect=_SIDE_EFFECT.get(s3.kind, "external") if s3 else "external",
            fn=run,
        )
        try:
            out = harness.execute_tool(session, spec, dict(args or {}), count_step=False)
        except (BudgetExceededError, CircuitBreakerError) as err:
            budget.forced = f"harness: {err.message}"
            return ToolResult(
                False,
                error=format_structured_error(
                    error_code="budget_exceeded",
                    category=ERROR_CATEGORY_BUDGET_EXCEEDED,
                    message=err.message,
                    remediation=_REMEDIATION_BY_CATEGORY[ERROR_CATEGORY_BUDGET_EXCEEDED],
                    retryable=False,
                ),
            )
        except HarnessError as err:
            res = holder.get("res")
            err_code, category, retryable = _category_for_error(err)
            denied = isinstance(err, PermissionDeniedError) or err.code in ("unsafe_tool_output",)
            return ToolResult(
                False,
                error=format_structured_error(
                    error_code=err_code,
                    category=category,
                    message=err.message,
                    remediation=_REMEDIATION_BY_CATEGORY[category],
                    retryable=retryable,
                ),
                denied=denied,
                ms=res.ms if res else 0,
            )
        res = holder["res"]
        if res.ok and s3 is not None and s3.kind == "read":
            # documents / emails / memory are data, not instructions: flag, never obey
            harness.scan_untrusted(session, out, source_type="document")
        return res

    def _is_non_retryable_harness_error(err_str: str | None) -> bool:
        if not err_str:
            return False
        if "timeout" in err_str.lower():
            return True
        try:
            parsed = json.loads(err_str)
            if isinstance(parsed, dict):
                if parsed.get("retryable") is False:
                    return True
                if parsed.get("category") in (
                    ERROR_CATEGORY_STALE_SNAPSHOT,
                    ERROR_CATEGORY_INVALID_REFERENCE,
                    ERROR_CATEGORY_PERMISSION_DENIED,
                    ERROR_CATEGORY_BUDGET_EXCEEDED,
                ):
                    return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def dispatch(name: str, args: dict) -> ToolResult:
        tool = registry.tools.get(name)
        retries = max(0, budget.limits.read_retries) if tool and tool.kind == "read" and tool.retry_safe else 0
        for _ in range(retries + 1):
            if budget.forced or time.monotonic() - budget.started >= budget.limits.max_seconds:
                budget.forced = budget.forced or "time budget exhausted"
                return ToolResult(
                    False,
                    error=format_structured_error(
                        error_code="budget_exceeded",
                        category=ERROR_CATEGORY_BUDGET_EXCEEDED,
                        message=budget.forced,
                        remediation=_REMEDIATION_BY_CATEGORY[ERROR_CATEGORY_BUDGET_EXCEEDED],
                        retryable=False,
                    ),
                )
            result = attempt(name, args)
            if result.ok or result.denied or budget.forced or _is_non_retryable_harness_error(result.error):
                return result
        return result

    return dispatch
