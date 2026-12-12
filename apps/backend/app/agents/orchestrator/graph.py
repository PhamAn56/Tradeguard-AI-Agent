"""F01 -- Core Agent V1 orchestration.

A small deterministic state machine (no LLM in the control path):

    ingest -> build_context -> run_checks (document | shipment | payment, in parallel)
           -> aggregate -> review_gate (awaiting human)

* state is persisted after every node, so a crashed run resumes where it stopped;
* every tool call goes through an allowlisted registry with timeout + retry and
  is written to the step trace;
* identical input (same tenant, transaction, documents, engine and rule versions)
  returns the existing run instead of creating a duplicate;
* a new document version creates a new run that supersedes the previous one,
  which is what F03 uses to void earlier approvals;
* if a check tool fails, a critical SYS-001 finding is added, so the result can
  only be BLOCKED -- never a silent READY.

LangGraph can replace this later; the node functions and tool contracts stay the same.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from app.engines import rules
from app.engines.risk_scoring.aggregate import decide
from app.engines.matching.document_check import document_check
from app.engines.payment_risk.payment_check import payment_check
from app.engines.verification.shipment_check import shipment_check
from app.schemas.transaction import Finding, Outcome, Severity, TransactionContext
from app.repositories.store import RunStore, now
from app.agents.tools.registry import CallRecord, Tool, ToolRegistry

ENGINE_VERSION = "core-agent-v1.0"
NODES = ["ingest", "build_context", "run_checks", "aggregate", "review_gate"]
CHECK_TOOLS = ["document_check", "shipment_check", "payment_check"]
REVIEWABLE_OR_REVIEWED = ("awaiting_review", "approved", "rejected", "fix_requested")


class TenantViolation(Exception):
    pass


# --------------------------------------------------------------------------- #
# Default tool implementations (D01/D02 will replace ingest/build_context)
# --------------------------------------------------------------------------- #
def _ingest(payload: dict) -> dict:
    """V1: payload is already-extracted JSON (output of D01/D02). Validate the contract."""
    return TransactionContext.model_validate(payload).model_dump(mode="json")


def canonical_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _build_context(ctx_json: dict) -> dict:
    ctx = TransactionContext.model_validate(ctx_json)
    foreign = [d.doc_id for d in ctx.all_docs() if d.tenant_id != ctx.tenant_id]
    if foreign:
        raise TenantViolation(f"documents from another tenant in context: {foreign}")
    manifest = {d.doc_id: d.version for d in ctx.all_docs()}
    return {"context": ctx_json, "context_hash": canonical_hash(ctx_json), "doc_manifest": manifest}


def _wrap_check(fn: Callable[[TransactionContext], list[Finding]]) -> Callable[[dict], list[dict]]:
    def run(ctx_json: dict) -> list[dict]:
        return [f.model_dump(mode="json") for f in fn(TransactionContext.model_validate(ctx_json))]
    return run


def _aggregate(ctx_json: dict, findings: list[dict]) -> dict:
    ctx = TransactionContext.model_validate(ctx_json)
    fs = [Finding.model_validate(f) for f in findings]
    return decide(ctx, fs).model_dump(mode="json")


def default_registry(backoff_s: float = 0.2) -> ToolRegistry:
    reg = ToolRegistry(allowlist={"ingest", "build_context", *CHECK_TOOLS, "aggregate"}, backoff_s=backoff_s)
    reg.register(Tool("ingest", _ingest, timeout_s=60))
    reg.register(Tool("build_context", _build_context, timeout_s=30, retries=0))
    reg.register(Tool("document_check", _wrap_check(document_check), timeout_s=20))
    reg.register(Tool("shipment_check", _wrap_check(shipment_check), timeout_s=20))
    reg.register(Tool("payment_check", _wrap_check(payment_check), timeout_s=20))
    reg.register(Tool("aggregate", _aggregate, timeout_s=10, retries=0))
    return reg


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #
class Engine:
    def __init__(self, store: Optional[RunStore] = None, registry: Optional[ToolRegistry] = None):
        self.store = store or RunStore()
        self.registry = registry or default_registry()

    # ------------------------------------------------------------------ API
    def run(self, payload: dict, force: bool = False) -> dict:
        tenant, tx = payload.get("tenant_id"), payload.get("transaction_id")
        if not tenant or not tx:
            raise ValueError("payload must contain tenant_id and transaction_id")
        run_key = canonical_hash({"t": tenant, "tx": tx, "in": payload, "engine": ENGINE_VERSION,
                                  "rules": rules.CATALOG_VERSION})
        if not force:
            done = self.store.find_by_key(tenant, run_key, REVIEWABLE_OR_REVIEWED)
            if done:
                done["deduplicated"] = True
                return done
        state = {
            "run_id": f"run_{uuid.uuid4().hex[:16]}",
            "run_key": run_key,
            "tenant_id": tenant,
            "transaction_id": tx,
            "status": "running",
            "completed_nodes": [],
            "payload": payload,
            "engine_version": ENGINE_VERSION,
            "catalog_version": rules.CATALOG_VERSION,
            "created_at": now(),
            "errors": [],
        }
        self.store.save(state)
        return self._advance(state)

    def resume(self, run_id: str, tenant_id: str) -> dict:
        state = self.store.load(run_id, tenant_id)
        if state is None:
            raise KeyError(run_id)
        if state["status"] not in ("failed", "running"):
            return state
        state["status"] = "running"
        return self._advance(state)

    def trace(self, run_id: str) -> list[dict]:
        return self.store.trace(run_id)

    # ------------------------------------------------------------ internals
    def _advance(self, state: dict) -> dict:
        for node in NODES:
            if node in state["completed_nodes"]:
                continue
            try:
                getattr(self, f"_node_{node}")(state)
            except TenantViolation as err:
                return self._stop(state, node, "rejected", err)
            except Exception as err:  # noqa: BLE001 -- persisted, resumable
                return self._stop(state, node, "failed", err)
            state["completed_nodes"].append(node)
            self.store.add_step(state["run_id"], node, True, detail="node completed")
            self.store.save(state)
        return state

    def _stop(self, state: dict, node: str, status: str, err: Exception) -> dict:
        state["status"] = status
        state["errors"].append({"node": node, "error": f"{type(err).__name__}: {err}", "at": now()})
        self.store.add_step(state["run_id"], node, False, detail=f"{type(err).__name__}: {err}")
        self.store.save(state)
        return state

    def _call(self, state: dict, node: str, tool: str, *args: Any) -> Any:
        recs: list[CallRecord] = []
        try:
            return self.registry.call(tool, *args, records=recs)
        finally:
            for r in recs:
                self.store.add_step(state["run_id"], node, r.ok, tool=r.tool, attempt=r.attempt,
                                    duration_ms=r.duration_ms, detail=r.error)

    # ---------------------------------------------------------------- nodes
    def _node_ingest(self, state: dict) -> None:
        state["context"] = self._call(state, "ingest", "ingest", state["payload"])

    def _node_build_context(self, state: dict) -> None:
        out = self._call(state, "build_context", "build_context", state["context"])
        state.update(context=out["context"], context_hash=out["context_hash"], doc_manifest=out["doc_manifest"])
        prev = self.store.latest_for_transaction(state["tenant_id"], state["transaction_id"], state["run_id"])
        if prev and prev.get("context_hash") and prev["context_hash"] != state["context_hash"]:
            old = prev.get("doc_manifest", {})
            state["supersedes"] = prev["run_id"]
            state["changed_docs"] = sorted(
                d for d in set(old) | set(out["doc_manifest"]) if old.get(d) != out["doc_manifest"].get(d)
            )
            self.store.set_status(prev["run_id"], "superseded")
            self.store.add_step(state["run_id"], "build_context", True,
                                detail=f"supersedes {prev['run_id']}; changed: {state['changed_docs']}")

    def _node_run_checks(self, state: dict) -> None:
        findings: list[dict] = []
        with ThreadPoolExecutor(max_workers=len(CHECK_TOOLS)) as pool:
            futs = {t: pool.submit(self._call, state, "run_checks", t, state["context"]) for t in CHECK_TOOLS}
            for tool, fut in futs.items():
                try:
                    findings.extend(fut.result())
                except Exception as err:  # noqa: BLE001
                    findings.append(_tool_failure_finding(tool, err))
                    state["errors"].append({"node": "run_checks", "tool": tool,
                                            "error": f"{type(err).__name__}: {err}", "at": now()})
        state["findings"] = findings

    def _node_aggregate(self, state: dict) -> None:
        state["decision"] = self._call(state, "aggregate", "aggregate", state["context"], state["findings"])

    def _node_review_gate(self, state: dict) -> None:
        # F01 stops here. Approval / reject / request-fix and recheck are F03.
        # Nothing in this engine sends email or moves money.
        state["status"] = "awaiting_review"
        state["approval"] = {
            "required": True,
            "allowed": state["decision"]["status"] != "blocked",
            "valid_for_context_hash": state["context_hash"],
        }


def _tool_failure_finding(tool: str, err: Exception) -> dict:
    r = rules.get("SYS-001")
    return Finding(
        rule_id=r.rule_id, rule_version=r.version, check="system", outcome=Outcome.ABSTAIN,
        severity=Severity.CRITICAL, subject=tool, reason_code="tool_error",
        message=f"{tool} did not complete ({type(err).__name__}); result cannot be trusted",
    ).model_dump(mode="json")
