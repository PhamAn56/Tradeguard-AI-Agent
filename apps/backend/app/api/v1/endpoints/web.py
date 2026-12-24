"""REST API + static UI for TradeGuard AI (V1 compatible + Scope S2 Harness & Human Control).

Run:  python -m app serve --seed   (from apps/backend)     ->  http://127.0.0.1:8000

Tenant comes from the X-Tenant-Id header (demo default: t-harbourline).
Auth mode ('demo' | 'strict'), RBAC, and Harness budgets are loaded fail-closed from configs/.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any

from fastapi import (
    Body,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.providers.base import ModelProvider
from app.agents.resolution_agent.resolution import TASK_STATUSES, build_resolution
from app.core.auth import AuthError, Principal, require_human, resolve_principal
from app.core.config import (
    ApprovalPolicyConfig,
    HarnessConfig,
    load_approval_policy,
    load_harness_config,
)
from app.core.paths import STATIC_DIR, SYNTHETIC_DIR
from app.core.redaction import redact_obj, redact_text
from app.documents.extraction.cache import ExtractionCache
from app.documents.extraction.hybrid import default_extraction_provider
from app.documents.parsers.eml import MAX_EML_BYTES, is_eml, parse_eml
from app.domain.context_builder import ServerContextBuilder, compute_documents_hash
from app.domain.payment_request import IdempotencyConflictError, PaymentRequestService
from app.domain.trust_boundary import TrustedBoundaryError, validate_client_submission
from app.harness import AgentHarness, GuardrailError
from app.harness.guardrails import validate_evidence_sources
from app.memory.experience import list_all as list_memory
from app.policies.readiness import OBLIGATIONS, is_v2_run, readiness_of, stored_gate
from app.repositories.store import RunStore
from app.schemas.v2_contracts import PaymentRequestCreate
from app.services.batch import MAX_FILES, process_batch
from app.services.review import (
    ReviewError,
    ReviewForbiddenError,
    active_waivers,
    approval_view,
    compute_readiness_status,
    confirm_trusted_data,
    grant_waiver,
    reverify,
    submit_feedback,
    submit_review,
    waiver_snapshot,
)
from app.services.s2_actions import (
    confirm_no_prior_payments,
    confirm_proposal,
    proposal_key,
    revoke,
    revoke_memory,
)

STATIC = STATIC_DIR
FIXTURES = SYNTHETIC_DIR
DEFAULT_TENANT = "t-harbourline"
MAX_UPLOAD = 2 * 1024 * 1024
DOC_KEYS = ["po", "invoice", "packing_list", "bill_of_lading", "payment_instruction"]
DOC_LABEL = {
    "po": "Purchase Order",
    "invoice": "Commercial Invoice",
    "packing_list": "Packing List",
    "bill_of_lading": "Bill of Lading",
    "payment_instruction": "Payment Instruction",
}


def create_app(
    db_path: str = "tradeguard.sqlite",
    seed: bool = False,
    *,
    harness_config: HarnessConfig | None = None,
    approval_policy: ApprovalPolicyConfig | None = None,
    tokens_map: dict[str, dict[str, Any]] | None = None,
    extraction_provider: ModelProvider | None = None,
) -> FastAPI:
    # Fail-closed configuration loading (AC-10)
    h_cfg = harness_config if harness_config is not None else load_harness_config()
    a_policy = approval_policy if approval_policy is not None else load_approval_policy()

    app = FastAPI(title="TradeGuard AI", version="2.0")
    store = RunStore(db_path)
    engine = Engine(store=store, registry=default_registry())
    harness = AgentHarness(h_cfg)
    pr_service = PaymentRequestService(store=store)
    ctx_builder = ServerContextBuilder(store=store)
    extraction_cache = ExtractionCache()
    if extraction_provider is not None:
        resolved_provider: ModelProvider | None = extraction_provider
        provider_status = f"injected:{getattr(extraction_provider, 'model', 'custom')}"
    else:
        resolved_provider, provider_status = default_extraction_provider()

    app.state.engine = engine
    app.state.store = store
    app.state.harness = harness
    app.state.harness_config = h_cfg
    app.state.approval_policy = a_policy
    app.state.pr_service = pr_service
    app.state.extraction_cache = extraction_cache
    app.state.extraction_provider = resolved_provider
    app.state.extraction_provider_status = provider_status

    @app.exception_handler(AuthError)
    def _handle_auth_error(_request: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse({"detail": exc.message, "code": exc.code}, status_code=exc.status_code)

    @app.exception_handler(ReviewForbiddenError)
    def _handle_review_forbidden(_request: Request, exc: ReviewForbiddenError) -> JSONResponse:
        return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=403)

    def tenant_of(x_tenant_id: str | None) -> str:
        return (x_tenant_id or DEFAULT_TENANT).strip()

    def _resolve(
        tenant: str,
        *,
        x_principal_type: str | None = None,
        x_role: str | None = None,
        x_auth_token: str | None = None,
        authorization: str | None = None,
        reviewer: str | None = None,
        require_role_header: bool = True,
    ) -> Principal:
        return resolve_principal(
            a_policy,
            tenant_id=tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            reviewer=reviewer,
            tokens_map=tokens_map,
            require_role_header=require_role_header,
        )

    def _enforce_human_task_action(
        principal: Principal,
        run_id: str,
        tenant: str,
        event_type: str,
        detail: dict[str, Any],
    ) -> None:
        if principal.principal_type != "human":
            if store.load(run_id, tenant) is not None:
                store.add_harness_audit(
                    run_id,
                    {
                        "principal_type": principal.principal_type,
                        "role": principal.role,
                        "actor_id": principal.actor_id,
                        "event_type": event_type,
                        "allowed": False,
                        "reason_code": "agent_forbidden",
                        "duration_ms": 0,
                        "detail": detail,
                    },
                    tenant_id=tenant,
                )
            require_human(principal)
        if not principal.legacy_bypass:
            role = (principal.role or "").strip().lower()
            rp = a_policy.roles.get(role)
            if rp is None or not rp.can_manage_tasks:
                if store.load(run_id, tenant) is not None:
                    store.add_harness_audit(
                        run_id,
                        {
                            "principal_type": principal.principal_type,
                            "role": principal.role,
                            "actor_id": principal.actor_id,
                            "event_type": event_type,
                            "allowed": False,
                            "reason_code": "insufficient_role",
                            "duration_ms": 0,
                            "detail": detail,
                        },
                        tenant_id=tenant,
                    )
                raise AuthError(
                    "insufficient_role",
                    f"Role '{principal.role}' is not permitted for {event_type}",
                    403,
                )

    def principal_dep(
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ) -> Principal:
        """Same principal/tenant check as the S2 routes, for the S1 Payment Request and S3 agent routes."""
        return _resolve(
            tenant_of(x_tenant_id),
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            require_role_header=False,
        )

    def _live_stale_reasons(st: dict, tenant: str) -> list[str]:
        """Re-check master/policy/history/documents/duplicates/confirmed_facts now (S1-03 / S2-05)."""
        pr_doc = (st.get("payload") or {}).get("_payment_request")
        pr_id = pr_doc.get("id") if isinstance(pr_doc, dict) else None
        if not pr_id:
            return []  # V1 run: no Payment Request context to re-verify
        pr = pr_service.get(tenant, pr_id)
        if pr is None:
            return ["payment_request_missing"]
        meta = ctx_builder.inspect_payment_request_context(
            tenant,
            pr,
            run_context=st.get("context") or st.get("payload"),
            confirmed_facts=st.get("confirmed_proposals"),
        )
        return list(meta.stale_reasons or [])

    def load_or_404(run_id: str, tenant: str) -> dict:
        st = store.load(run_id, tenant)
        if st is None:
            raise HTTPException(404, "run not found")
        return st

    def _record_harness_telemetry(st: dict, tenant: str, payload: dict) -> None:
        run_id = st.get("run_id")
        if not run_id or st.get("status") in ("failed", "rejected"):
            return
        if store.load(run_id, tenant) is None:
            return
        if store.list_harness_audit(run_id, tenant):
            return
        session = harness.start_session(
            run_id=run_id,
            principal_type="agent",
            actor_id="agent",
            store=None,
        )
        harness.scan_untrusted(session, payload, source_type="document")
        readiness = compute_readiness_status(st)
        dec = st.get("decision") or {}
        session.audit.record(
            event_type="verification_completed",
            principal_type="agent",
            actor_id="agent",
            allowed=True,
            reason_code=readiness.lower(),
            detail={
                "readiness": readiness,
                "decision": dec.get("status"),
                "engine_used": "v1_engine",
                "finding_count": len(dec.get("findings") or []),
            },
        )
        for ev in session.audit.events:
            store.add_harness_audit(run_id, ev, tenant_id=tenant)

    def _build_harness_summary(audit_events: list[dict[str, Any]]) -> dict[str, Any]:
        blocked_calls = sum(1 for e in audit_events if not e.get("allowed", True))
        guardrail_alerts = sum(
            1
            for e in audit_events
            if e.get("event_type") == "guardrail_alert"
            or e.get("reason_code") == "prompt_injection_detected"
        )
        tool_events = [
            e for e in audit_events if e.get("event_type") in ("tool_executed", "tool_error")
        ]
        tokens_used = 0
        cost_used = 0.0
        duration_ms_total = 0
        for ev in audit_events:
            duration_ms_total += int(ev.get("duration_ms") or 0)
            usage = (ev.get("detail") or {}).get("usage")
            if isinstance(usage, dict):
                tokens_used += int(usage.get("tokens") or 0)
                cost_used += float(usage.get("cost_usd") or 0.0)
        return {
            "budget": {
                "limits": h_cfg.budget.model_dump(),
                "used": {
                    "steps": len(tool_events),
                    "tool_calls": len(tool_events),
                    "tokens": tokens_used,
                    "cost_usd": round(cost_used, 6),
                    "wall_time_sec": round(duration_ms_total / 1000.0, 3),
                },
            },
            "total_events": len(audit_events),
            "blocked_calls": blocked_calls,
            "guardrail_alerts": guardrail_alerts,
        }

    def summary(st: dict) -> dict:
        ctx = st.get("context") or st.get("payload") or {}
        inv = ctx.get("invoice") or {}
        po = ctx.get("po") or {}
        val = lambda d, k: (d.get(k) or {}).get("value") if isinstance(d.get(k), dict) else d.get(k)  # noqa: E731
        d = st.get("decision") or {}
        return {
            "run_id": st["run_id"],
            "transaction_id": st["transaction_id"],
            "status": st["status"],
            "decision": d.get("status"),
            "counts": d.get("counts", {}),
            "open_findings": sum(
                1 for f in d.get("findings", []) if f["outcome"] != "pass" and f["severity"] != "info"
            ),
            "supplier_id": ctx.get("supplier_id"),
            "po_number": val(po, "po_number"),
            "invoice_number": val(inv, "invoice_number"),
            "amount": val(inv, "total"),
            "currency": val(inv, "currency"),
            "created_at": st["created_at"],
            "supersedes": st.get("supersedes"),
            "errors": st.get("errors", []),
        }

    def run_payload(payload: dict, tenant: str, revision_of: str | None) -> dict:
        if not isinstance(payload, dict):
            raise HTTPException(400, "body must be a JSON object")
        if payload.get("tenant_id") is not None and payload.get("tenant_id") != tenant:
            raise HTTPException(403, "payload tenant does not match your tenant")
        embedded_sources: list[Any] = []

        def _collect(node: Any) -> None:  # nested source tags count too (Invariant #11)
            if isinstance(node, dict):
                if node.get("source_type") is not None:
                    embedded_sources.append({"source_type": node["source_type"]})
                raw_emb = node.get("evidence_sources")
                if raw_emb is not None:
                    embedded_sources.extend(raw_emb if isinstance(raw_emb, list) else [raw_emb])
                for v in node.values():
                    _collect(v)
            elif isinstance(node, list):
                for v in node:
                    _collect(v)

        _collect(payload)
        if embedded_sources:
            try:
                validate_evidence_sources(
                    embedded_sources,
                    block_memory_as_evidence=h_cfg.guardrails.block_memory_as_evidence,
                )
            except GuardrailError as exc:
                return JSONResponse(
                    status_code=422,
                    content=redact_obj({"detail": str(exc), "reason_code": exc.code}),
                )
        try:
            submission = validate_client_submission(payload)
        except TrustedBoundaryError as err:
            return JSONResponse(
                {"code": err.code, "detail": err.message, "forbidden_fields": err.forbidden_fields},
                status_code=422,
            )
        if revision_of and submission.transaction_id != revision_of:
            raise HTTPException(400, f"revision must be for transaction {revision_of}, "
                                     f"file is for {submission.transaction_id}")
        linked_pr = (
            pr_service.get(tenant, submission.payment_request_id)
            if submission.payment_request_id
            else None
        )
        hydrated, _meta = ctx_builder.build_from_client_submission(
            tenant, submission, payment_request=linked_pr
        )
        st = engine.run(hydrated)
        if st["status"] in ("failed", "rejected"):
            raise HTTPException(
                422,
                redact_obj(
                    {
                        "message": "run did not complete",
                        "status": st["status"],
                        "errors": st["errors"],
                        "run_id": st["run_id"],
                    }
                ),
            )
        _record_harness_telemetry(st, tenant, payload)
        return redact_obj({**summary(st), "deduplicated": bool(st.get("deduplicated"))})

    # ------------------------------------------------------------------ API
    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/config/ui")
    def config_ui():
        return {
            "auth_mode": a_policy.auth_mode,
            "single_approval_limit_usd": a_policy.two_level_approval.threshold_usd,
            "two_level_approval": {
                "threshold_usd": a_policy.two_level_approval.threshold_usd,
                "step2_required_roles": list(a_policy.two_level_approval.step2_required_roles),
                "require_distinct_actor": a_policy.two_level_approval.require_distinct_actor,
                "unknown_currency_requires_two_level": (
                    a_policy.two_level_approval.unknown_currency_requires_two_level
                ),
            },
            "roles": {
                role_name: {
                    "label_en": rp.label_en,
                    "label_vi": rp.label_vi,
                    "can_approve": rp.can_approve,
                    "max_single_approval_usd": rp.max_single_approval_usd,
                    "can_step1_above_limit": rp.can_step1_above_limit,
                    "can_step2": rp.can_step2,
                    "can_confirm_trusted_data": rp.can_confirm_trusted_data,
                    "can_feedback": rp.can_feedback,
                    "can_request_fix": rp.can_request_fix,
                    "can_reject": rp.can_reject,
                    "can_manage_tasks": rp.can_manage_tasks,
                }
                for role_name, rp in a_policy.roles.items()
            },
            "harness_budget": h_cfg.budget.model_dump(),
        }

    @app.get("/api/transactions")
    def transactions(
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        principal = _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            require_role_header=False,
        )
        latest: dict[str, dict] = {}
        versions: dict[str, int] = {}
        for st in store.list_runs(tenant):
            if st["status"] in ("failed", "rejected", "running"):
                continue
            versions[st["transaction_id"]] = versions.get(st["transaction_id"], 0) + 1
            if st["status"] != "superseded" and st["transaction_id"] not in latest:
                latest[st["transaction_id"]] = st
        out = []
        for tx, st in latest.items():
            s = summary(st)
            av = approval_view(store, st, principal=principal, policy=a_policy)
            s["runs"] = versions[tx]
            s["approval"] = av["last"]
            s["readiness_status"] = av["readiness_status"]
            s["execution_status"] = av["execution_status"]
            s["approval_status"] = av["approval_status"]
            s["snapshot_changed"] = av["snapshot_changed"]
            s["requires_two_level"] = av["requires_two_level"]
            s["is_v2"] = bool(is_v2_run(st))
            out.append(s)
        return redact_obj(sorted(out, key=lambda r: r["created_at"], reverse=True))

    @app.post("/api/runs")
    async def create_run(
        file: UploadFile = File(...),
        revision_of: str | None = Query(None),
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            require_role_header=False,
        )
        name = (file.filename or "").lower()
        raw = await file.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "file larger than 2 MB")
        if not name.endswith(".json"):
            raise HTTPException(
                415,
                "This endpoint takes a transaction JSON. Send PDF/scan/Excel documents to /api/batches.",
            )
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise HTTPException(400, f"not valid JSON: {err}") from err
        return run_payload(payload, tenant, revision_of)

    @app.post("/api/batches")
    async def create_batch(
        files: list[UploadFile] = File(...),
        transaction_id: str | None = Form(None),
        revision_of: str | None = Form(None),
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            require_role_header=False,
        )
        if len(files) > MAX_FILES:
            raise HTTPException(413, f"at most {MAX_FILES} files per upload")
        blobs = []
        for f in files:
            data = await f.read(10 * 1024 * 1024 + 1)
            blobs.append((f.filename or "file", data))
        if revision_of and not store.list_runs(tenant, revision_of):
            raise HTTPException(404, "transaction to revise not found")
        job = process_batch(
            store,
            engine,
            tenant,
            blobs,
            transaction_id=(transaction_id or "").strip() or None,
            revision_of=revision_of,
        )
        if job["status"] != "done":
            return JSONResponse(
                redact_obj({"detail": job.get("error") or "upload failed", "job": job}),
                status_code=422,
            )
        st = store.load(job["run_id"], tenant)
        if st is not None:
            _record_harness_telemetry(st, tenant, st.get("payload") or {})
        return redact_obj({**job, "run": summary(st) if st is not None else None})

    @app.get("/api/jobs/{job_id}")
    def get_job(
        job_id: str,
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            require_role_header=False,
        )
        job = store.get_job(tenant, job_id)
        if not job:
            raise HTTPException(404, "job not found")
        return redact_obj(job)

    @app.get("/api/files/{sha}")
    def get_file(
        sha: str,
        x_tenant_id: str | None = Header(None),
        tenant: str | None = Query(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        eff_tenant = tenant_of(x_tenant_id or tenant)
        _resolve(
            eff_tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            require_role_header=False,
        )
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise HTTPException(404)
        f = store.get_file(eff_tenant, sha)
        if not f:
            raise HTTPException(404)
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", f["filename"] or "document")
        return Response(
            f["data"],
            media_type=f["mime"],
            headers={
                "Content-Disposition": f'inline; filename="{safe}"',
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self'; style-src 'unsafe-inline'",
            },
        )

    @app.post("/api/runs/json")
    def create_run_json(
        payload: dict = Body(...),
        revision_of: str | None = Query(None),
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            require_role_header=False,
        )
        return run_payload(payload, tenant, revision_of)

    # ---------------------------------------------- S1-03 Payment Request APIs
    @app.post("/api/payment-requests")
    def create_payment_request(
        body: dict = Body(...),
        principal: Principal = Depends(principal_dep),
        x_tenant_id: str | None = Header(None),
        x_actor_id: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        try:
            req = PaymentRequestCreate.model_validate(body)
        except ValidationError as err:
            return JSONResponse(
                {"code": "trusted_boundary_violation", "detail": str(err), "errors": err.errors()},
                status_code=422,
            )
        if principal.auth_mode == "strict":
            actor = principal.actor_id
        else:
            actor = (x_actor_id or "ap.demo").strip() or "ap.demo"
        try:
            pr, meta, deduplicated = pr_service.create(tenant, req, created_by=actor)
        except IdempotencyConflictError as err:
            return JSONResponse({"code": err.code, "detail": err.message}, status_code=409)
        return {
            "payment_request": pr.model_dump(mode="json"),
            "server_context": redact_obj(meta.model_dump(mode="json")),
            "v2_readiness_status": meta.v2_readiness_status,
            "deduplicated": deduplicated,
        }

    @app.get("/api/payment-requests")
    def list_payment_requests(
        invoice_ref: str | None = Query(None),
        principal: Principal = Depends(principal_dep),
        x_tenant_id: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        return [p.model_dump(mode="json") for p in pr_service.list(tenant, invoice_ref=invoice_ref)]

    @app.get("/api/payment-requests/{pr_id}")
    def get_payment_request(pr_id: str, principal: Principal = Depends(principal_dep), x_tenant_id: str | None = Header(None)):
        tenant = tenant_of(x_tenant_id)
        pr = pr_service.get(tenant, pr_id)
        if pr is None:
            raise HTTPException(404, "payment request not found")
        run_ctx = pr_service.latest_run_context(tenant, pr)
        meta = ctx_builder.inspect_payment_request_context(tenant, pr, run_context=run_ctx)
        return {
            "payment_request": pr.model_dump(mode="json"),
            "server_context": redact_obj(meta.model_dump(mode="json")),
            "v2_readiness_status": meta.v2_readiness_status,
        }

    @app.post("/api/payment-requests/{pr_id}/documents")
    async def upload_payment_request_documents(
        pr_id: str,
        principal: Principal = Depends(principal_dep),
        files: list[UploadFile] = File(...),
        revision_of: str | None = Form(None),
        x_tenant_id: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        pr = pr_service.get(tenant, pr_id)
        if pr is None:
            raise HTTPException(404, "payment request not found")
        if len(files) > MAX_FILES:
            raise HTTPException(413, f"at most {MAX_FILES} files per upload")
        blobs, emails, seen_email_hashes = [], [], set()
        for f in files:
            name, data = f.filename or "file", await f.read(10 * 1024 * 1024 + 1)
            if not is_eml(name):
                blobs.append((name, data))
                continue
            if len(data) > MAX_EML_BYTES:
                raise HTTPException(413, f"{name}: email larger than {MAX_EML_BYTES // 1024 // 1024} MB")
            try:
                parsed_email = parse_eml(data)
            except ValueError as err:
                raise HTTPException(422, f"{name}: {err}") from err
            ehash = parsed_email.get("content_sha256")
            if ehash not in seen_email_hashes:
                seen_email_hashes.add(ehash)
                emails.append(parsed_email)
        if not blobs:
            raise HTTPException(422, "attach the trade documents together with the emails")
        tx_hint = revision_of or pr.transaction_id
        if revision_of and not store.list_runs(tenant, revision_of):
            raise HTTPException(404, "transaction to revise not found")
        pre_meta = ctx_builder.inspect_payment_request_context(tenant, pr)
        job = process_batch(
            store,
            engine,
            tenant,
            blobs,
            transaction_id=tx_hint,
            revision_of=revision_of,
            payment_request=pr.model_dump(mode="json"),
            server_context_meta=pre_meta.model_dump(mode="json"),
            use_hybrid=True,
            provider=getattr(app.state, "extraction_provider", None),
            extraction_cache=extraction_cache,
        )
        if job["status"] != "done":
            return JSONResponse({"detail": job.get("error") or "upload failed", "job": job}, status_code=422)
        st = store.load(job["run_id"], tenant)
        if st is not None and isinstance(st.get("payload"), dict) and emails:
            st["payload"]["_emails"] = emails  # read by the agent's search_emails; never by the Policy Gate
        run_ctx = (st.get("context") or st.get("payload")) if st else None
        if isinstance(run_ctx, dict) and emails:
            run_ctx["_emails"] = emails
        docs_hash = compute_documents_hash(run_ctx)
        updated_pr = pr_service.link_batch(
            tenant,
            pr_id,
            job_id=job["job_id"],
            run_id=job.get("run_id"),
            transaction_id=job.get("transaction_id"),
            documents_hash=docs_hash,
        )
        updated_pr, meta, _ = pr_service.refresh_snapshot(
            tenant,
            pr_id,
            run_context=run_ctx,
            confirmed_facts=(st.get("confirmed_proposals") if st else None),
        )
        if st is not None and isinstance(st.get("payload"), dict):
            st["payload"]["_payment_request"] = updated_pr.model_dump(mode="json")
            st["payload"]["_server_context"] = meta.model_dump(mode="json")
            if emails:
                st["payload"]["_emails"] = emails  # read by the agent's search_emails; never by the Policy Gate
            store.save(st)
        return {
            "payment_request": updated_pr.model_dump(mode="json"),
            "server_context": redact_obj(meta.model_dump(mode="json")),
            "v2_readiness_status": meta.v2_readiness_status,
            "job": job,
            "run": summary(st) if st else None,
        }

    @app.get("/api/runs/{run_id}")
    def run_detail(
        run_id: str,
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        principal = _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            require_role_header=False,
        )
        st = load_or_404(run_id, tenant)
        ctx = st.get("context") or {}
        docs = []
        files = (st.get("payload") or {}).get("_files") or {}
        for k in DOC_KEYS:
            if ctx.get(k):
                docs.append(
                    {
                        "key": k,
                        "label": DOC_LABEL[k],
                        **ctx[k],
                        "file": files.get(ctx[k]["doc_id"]),
                    }
                )
        for sd in ctx.get("supporting_docs", []):
            docs.append({"key": "supporting", "label": sd.get("doc_type", "Document"), **sd})
        checklist = st.get("decision", {}).get("callback_checklist", [])
        cstate = store.checklist_state(run_id)
        history = [summary(h) for h in store.list_runs(tenant, st["transaction_id"])]
        av = approval_view(store, st, principal=principal, policy=a_policy)
        audit_events = store.list_harness_audit(run_id, tenant)
        trusted_confs = store.list_trusted_confirmations(run_id, tenant)
        feedbacks = store.list_review_feedback(run_id, tenant)
        return redact_obj(
            {
                **summary(st),
                "readiness_status": av["readiness_status"],
                "execution_status": av["execution_status"],
                "approval_status": av["approval_status"],
                "snapshot_changed": av["snapshot_changed"],
                "requires_two_level": av["requires_two_level"],
                "decision": st.get("decision"),
                "context_hash": st.get("context_hash"),
                "changed_docs": st.get("changed_docs", []),
                "docs": docs,
                "verified_beneficiary": ctx.get("verified_beneficiary"),
                "payment_terms": ctx.get("payment_terms"),
                "checklist": [{**c, **cstate.get(i, {"done": False})} for i, c in enumerate(checklist)],
                "approval": av,
                "resolution": build_resolution(st, store.task_state(run_id)),
                "history": history,
                "trace": store.trace(run_id),
                "harness_summary": _build_harness_summary(audit_events),
                "trusted_confirmations": trusted_confs,
                "review_feedback": feedbacks,
                "experience_memory": list_memory(store, tenant, ctx["supplier_id"]) if ctx.get("supplier_id") else [],
                "waivers": store.list_waivers(run_id, tenant),
                "is_v2": is_v2_run(st),
                "agent": st.get("agent_v2"),
                "engine_version": st.get("engine_version"),
                "catalog_version": st.get("catalog_version"),
            }
        )

    @app.get("/api/runs/{run_id}/harness")
    def run_harness(
        run_id: str,
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            require_role_header=False,
        )
        load_or_404(run_id, tenant)
        audit_events = store.list_harness_audit(run_id, tenant)
        approval_steps = store.list_approval_steps(run_id, tenant)
        trusted_confs = store.list_trusted_confirmations(run_id, tenant)
        feedbacks = store.list_review_feedback(run_id, tenant)
        return redact_obj(
            {
                "run_id": run_id,
                **_build_harness_summary(audit_events),
                "harness_audit": audit_events,
                "approval_steps": approval_steps,
                "trusted_confirmations": trusted_confs,
                "review_feedback": feedbacks,
            }
        )

    # ---- V2 agent (S3-03). The deterministic decision above stays the gate; these
    # endpoints only add the agent's investigation and explanation.
    @app.post("/api/runs/{run_id}/evaluate")
    def evaluate_run(run_id: str, principal: Principal = Depends(principal_dep), body: dict = Body(default={}), x_tenant_id: str | None = Header(None)):
        from app.agents.runtime.service import evaluate  # noqa: PLC0415
        tenant = tenant_of(x_tenant_id)
        st = load_or_404(run_id, tenant)
        _enforce_human_task_action(principal, run_id, tenant, "evaluate", {})
        variant = (body or {}).get("variant", "v2")
        if variant not in ("v2", "v1_75"):
            raise HTTPException(400, "variant must be 'v2' or 'v1_75'")
        if not is_v2_run(st):
            return redact_obj(evaluate(st, store, variant=variant))
        with store.review_transaction(run_id, tenant):
            st = load_or_404(run_id, tenant)
            if st["status"] not in ("awaiting_review", "fix_requested", "pending_second_approval"):
                raise HTTPException(409, "Run closed")
            try:
                seen = waiver_snapshot(st)
                pr_doc = (st.get("payload") or {}).get("_payment_request")
                pr_id = pr_doc.get("id") if isinstance(pr_doc, dict) else None
                snap_changed = False
                if pr_id:
                    import hashlib as _hashlib  # noqa: PLC0415

                    updated_pr, fresh_meta, snap_changed = pr_service.refresh_snapshot(
                        tenant,
                        pr_id,
                        run_context=st.get("context") or st.get("payload"),
                        confirmed_facts=st.get("confirmed_proposals"),
                    )
                    st["payload"]["_payment_request"] = updated_pr.model_dump(mode="json")
                    st["payload"]["_server_context"] = fresh_meta.model_dump(mode="json")
                    if snap_changed:
                        st.pop("policy_gate", None)
                        st.pop("agent_v2", None)
                        st["context_hash"] = _hashlib.sha256(
                            f"{st.get('context_hash') or ''}|{fresh_meta.verification_snapshot_id or fresh_meta.snapshot_hash}".encode()
                        ).hexdigest()
                        store.invalidate_approval_steps(run_id, tenant)
                        if st["status"] == "pending_second_approval":
                            st["status"] = "awaiting_review"
                    store.save(st)
                st = reverify(store, st, a_policy, persist=True)
                if snap_changed or (seen and seen != waiver_snapshot(st)):
                    store.invalidate_approval_steps(run_id, tenant)
                    if st["status"] == "pending_second_approval":
                        st["status"] = "awaiting_review"
                        store.save(st)
            except KeyError as exc:
                raise HTTPException(409, f"payment_request_missing: {exc}") from exc
            except ReviewError as exc:
                raise HTTPException(409, str(exc)) from exc
        result = evaluate(st, store, variant=variant, save=False)
        result["verification"]["gate_run_now"] = True
        with store.review_transaction(run_id, tenant):
            latest = load_or_404(run_id, tenant)
            if latest.get("policy_gate") != st.get("policy_gate") or latest["status"] != st["status"] or latest["context_hash"] != st["context_hash"]:
                raise HTTPException(409, "Run changed")
            latest["agent_v2"] = result
            store.save(latest)
        return redact_obj(result)

    def history_status_of(st):
        pr = (st.get("payload") or {}).get("_payment_request") or {}
        return pr_service.get_payment_history(
            st["tenant_id"], pr.get("supplier_id") or "", pr.get("invoice_ref") or "", pr.get("currency") or "").status.value

    def ledger_view(st, principal):
        pg = stored_gate(st) or {}
        agent = st.get("agent_v2") or {}
        payload = st.get("payload") or {}
        stale = _live_stale_reasons(st, st["tenant_id"])
        obligations = {}
        for oid in OBLIGATIONS:
            o = pg.get("obligations", {}).get(oid, {"status": "PENDING", "open": []})
            rules = []
            for rule in pg.get("rules", {}).get(oid, []):
                details = [{k: f.get(k) for k in ("subject", "expected", "actual", "severity", "evidence")}
                           for f in st["decision"]["findings"]
                           if f["rule_id"] in (rule.get("v1_code"), rule["rule_id"])]
                rules.append({**rule, "findings": details})
            obligations[oid] = {**o, "rule_results": rules}
        approval = approval_view(store, st, principal=principal, policy=a_policy)
        role = a_policy.roles.get(principal.role)
        human = principal.principal_type == "human" and approval["can_review"]
        if stale:
            approval["can_approve"] = False
        confirmed_facts: list[dict[str, Any]] = []
        raw_proposals = st.get("confirmed_proposals")
        if isinstance(raw_proposals, list) and raw_proposals:
            for item in raw_proposals:
                if not isinstance(item, dict):
                    continue
                cf = item.get("confirmed_fact")
                if isinstance(cf, dict):
                    confirmed_facts.append(dict(cf))
                elif isinstance(item.get("fact"), dict):
                    confirmed_facts.append(dict(item["fact"]))
                else:
                    confirmed_facts.append(dict(item))
        else:
            raw_supporting = st.get("_confirmed_supporting_facts") or payload.get("_confirmed_supporting_facts")
            if isinstance(raw_supporting, list):
                confirmed_facts = [dict(item) for item in raw_supporting if isinstance(item, dict)]
        verification_snapshot_id = (
            (st.get("_server_context") or {}).get("verification_snapshot_id")
            or (payload.get("_server_context") or {}).get("verification_snapshot_id")
            or st.get("verification_snapshot_id")
            or None
        )
        provider_mode = agent.get("provider_mode")
        actual_variant = agent.get("actual_variant")
        requested_variant = agent.get("requested_variant")
        # Who investigated, not where tasks came from: a live V2 run may still carry template tasks (REL-H6).
        fallback_used = bool(
            provider_mode in ("deterministic_fallback", "injected")
            or (requested_variant == "v2" and actual_variant and actual_variant != "v2")
            or (provider_mode == "live" and agent.get("stop_reason") == "SYSTEM_FAILURE")
        )
        agent_view = {
            k: agent.get(k)
            for k in (
                "actual_variant",
                "requested_variant",
                "provider_mode",
                "stop_reason",
                "note",
                "trace",
                "tasks",
                "template_fallback_tasks",
                "skills",
                "budget",
            )
        }
        agent_view["fallback_used"] = fallback_used
        return redact_obj(dict(run_id=st["run_id"], snapshot=st["context_hash"],
            verification_snapshot_id=verification_snapshot_id,
            payment_request_id=(payload.get("_payment_request") or {}).get("id"),
            missing_documents=[k for k in DOC_KEYS if not payload.get(k)],
            can_waive=bool(human and role and role.can_waive),
            can_confirm=bool(human and role and role.can_confirm_trusted_data),
            ledger_snapshot=pg.get("ledger_context_hash"), readiness=readiness_of(st).status,
            complete=pg.get("complete", False), obligations=obligations, stale=stale,
            stop_reason=pg.get("stop_reason"), status=st["status"], approval=approval,
            facts=[{**f, "key": proposal_key(st, f)} for f in agent.get("facts", [])],
            confirmed_facts=confirmed_facts,
            agent=agent_view,
            payment_history_status=history_status_of(st),
            waivers=list(active_waivers(store, st, a_policy).values())))

    @app.get("/api/runs/{run_id}/ledger")
    def ledger(run_id: str, principal: Principal = Depends(principal_dep), x_tenant_id: str | None = Header(None)):
        st = load_or_404(run_id, tenant_of(x_tenant_id))
        if not is_v2_run(st):
            raise HTTPException(404, "No V2 ledger")
        if stored_gate(st) and st["status"] in ("awaiting_review", "pending_second_approval", "fix_requested"):
            try:
                live = reverify(store, st, a_policy, persist=False)
            except ReviewError as exc:
                raise HTTPException(409, str(exc)) from exc
            view = ledger_view(live, principal)
            if waiver_snapshot(st) != waiver_snapshot(live) or readiness_of(st).status != readiness_of(live).status:
                view["stale"].append("verification_changed")
                view["approval"]["can_approve"] = False
                view["facts"] = []
            return view
        return ledger_view(st, principal)

    @app.post("/api/runs/{run_id}/waivers/{seq}/revoke")
    def revoke_endpoint(run_id: str, seq: int, body: dict = Body(...),
                        principal: Principal = Depends(principal_dep), x_tenant_id: str | None = Header(None)):
        tenant = tenant_of(x_tenant_id)
        _enforce_human_task_action(principal, run_id, tenant, "revoke", {})
        role = a_policy.roles.get(principal.role)
        if not role or not role.can_waive:
            raise HTTPException(403, "Controller required")
        actor = principal.actor_id if principal.auth_mode == "strict" else str(body.get("reviewer") or "").strip()
        reason = str(body.get("reason") or "").strip()
        if not actor or not reason:
            raise HTTPException(422, "Reviewer and reason required")
        try:
            with store.review_transaction(run_id, tenant):
                st = revoke(store, load_or_404(run_id, tenant), seq, actor, reason, a_policy)
        except ReviewError as err:
            raise HTTPException(409, str(err)) from err
        return ledger_view(st, principal)

    @app.post("/api/runs/{run_id}/payment-history/confirm-none")
    def confirm_no_prior_payments_endpoint(run_id: str, body: dict = Body(...), principal: Principal = Depends(principal_dep),
                                           x_tenant_id: str | None = Header(None)):
        tenant = tenant_of(x_tenant_id)
        try:
            with store.review_transaction(run_id, tenant):
                try:
                    confirm_no_prior_payments(store, load_or_404(run_id, tenant), principal,
                                              body.get("source"), body.get("reviewer"))
                except ReviewForbiddenError as exc:  # caught inside so the audit row is committed
                    return _handle_review_forbidden(None, exc)
        except ReviewError as err:
            code = {"not_found": 404, "missing_source": 400}.get(err.code, 409)
            return JSONResponse({"detail": str(err), "code": err.code}, status_code=code)
        return ledger_view(load_or_404(run_id, tenant), principal)

    @app.get("/api/runs/{run_id}/agent")
    def agent_result(run_id: str, principal: Principal = Depends(principal_dep), x_tenant_id: str | None = Header(None)):
        st = load_or_404(run_id, tenant_of(x_tenant_id))
        return redact_obj(st.get("agent_v2") or {"ran": False, "reason": "not evaluated yet"})

    @app.get("/api/runs/{run_id}/explain")
    def explain_run(run_id: str, principal: Principal = Depends(principal_dep), audience: str = Query("ap"), x_tenant_id: str | None = Header(None)):
        from app.agents.runtime.explain import explain  # noqa: PLC0415
        if audience not in ("ap", "cfo"):
            raise HTTPException(400, "audience must be 'ap' or 'cfo'")
        return explain(load_or_404(run_id, tenant_of(x_tenant_id)), audience)

    @app.post("/api/runs/{run_id}/checklist/{idx}")
    def tick(
        run_id: str,
        idx: int,
        body: dict = Body(...),
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        principal = _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            reviewer=body.get("by"),
            require_role_header=True,
        )
        _enforce_human_task_action(principal, run_id, tenant, "checklist_update", {"idx": idx})
        st = load_or_404(run_id, tenant)
        steps = (st.get("decision") or {}).get("callback_checklist") or []
        if not 0 <= idx < len(steps):
            raise HTTPException(404, "no such checklist step")
        if not approval_view(store, st, principal=principal, policy=a_policy)["can_review"]:
            raise HTTPException(409, f"run is {st['status']}")
        by = principal.actor_id if principal.auth_mode == "strict" else (body.get("by") or "").strip()
        if body.get("done") and not by:
            raise HTTPException(400, "say who completed the step")
        store.set_check(run_id, idx, bool(body.get("done")), by or None)
        store.add_step(
            run_id,
            "checklist",
            True,
            detail=f"step {idx + 1} {'done' if body.get('done') else 'reopened'}"
            f"{' by ' + by if by else ''}",
        )
        return {"ok": True}

    @app.post("/api/runs/{run_id}/tasks/{task_id:path}")
    def update_task(
        run_id: str,
        task_id: str,
        body: dict = Body(...),
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        principal = _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            reviewer=body.get("by"),
            require_role_header=True,
        )
        _enforce_human_task_action(principal, run_id, tenant, "task_update", {"task_id": task_id})
        st = load_or_404(run_id, tenant)
        if not approval_view(store, st, principal=principal, policy=a_policy)["can_review"]:
            raise HTTPException(409, f"run is {st['status']}")
        tasks = {t["task_id"]: t for t in build_resolution(st)["tasks"]}
        if task_id not in tasks:
            raise HTTPException(404, "no such task")
        status = body.get("status")
        by = principal.actor_id if principal.auth_mode == "strict" else (body.get("by") or "").strip()
        note = (body.get("note") or "").strip() or None
        if status not in TASK_STATUSES:
            raise HTTPException(400, f"status must be one of {TASK_STATUSES}")
        if not by:
            raise HTTPException(400, "say who is updating the task")
        if status == "waived":
            if tasks[task_id]["severity"] == "critical":
                raise HTTPException(409, "critical findings cannot be waived; fix them with a corrected document")
            if not note:
                raise HTTPException(400, "a reason is required to waive a finding")
        store.set_task(run_id, task_id, status, note, by)
        store.add_step(run_id, "resolution", True, detail=f"{task_id} -> {status} by {by}")
        return {"ok": True}

    @app.post("/api/runs/{run_id}/review")
    def review(
        run_id: str,
        body: dict = Body(...),
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        principal = _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            reviewer=body.get("reviewer"),
            require_role_header=True,
        )
        try:
            with store.review_transaction(run_id, tenant):
                st = store.load(run_id, tenant)
                if body.get("action") == "approve" and st is not None:
                    stale = _live_stale_reasons(st, tenant)
                    if stale:
                        return JSONResponse(
                            {"detail": f"stale_context: trusted context changed ({', '.join(stale)}); "
                                       "re-verify before approval", "code": "stale_context"},
                            status_code=409,
                        )
                try:
                    rec = submit_review(
                        store,
                        run_id,
                        tenant,
                        body.get("action", ""),
                        body.get("reviewer", ""),
                        body.get("note"),
                        body.get("acknowledged") or [],
                        principal=principal,
                        policy=a_policy,
                    )
                except ReviewForbiddenError as exc:
                    return _handle_review_forbidden(None, exc)
        except ReviewError as err:
            code = 404 if err.code == "not_found" else 409
            return JSONResponse({"detail": str(err), "code": err.code}, status_code=code)
        return redact_obj(rec)

    @app.post("/api/runs/{run_id}/waivers")
    def waive(
        run_id: str,
        body: dict = Body(...),
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        principal = _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            reviewer=body.get("reviewer"),
            require_role_header=True,
        )
        try:
            with store.review_transaction(run_id, tenant):
                try:
                    rec = grant_waiver(
                        store,
                        run_id,
                        tenant,
                        principal,
                        body.get("finding_key", ""),
                        body.get("reason", ""),
                        body.get("evidence_ref", ""),
                        expires_at=body.get("expires_at"),
                        policy=a_policy,
                    )
                except ReviewForbiddenError as exc:
                    return _handle_review_forbidden(None, exc)
        except ReviewError as err:
            code = 404 if err.code == "not_found" else 409
            return JSONResponse({"detail": str(err), "code": err.code}, status_code=code)
        return redact_obj(rec)

    @app.post("/api/runs/{run_id}/confirm-trusted-data")
    def confirm_trusted(
        run_id: str,
        body: dict = Body(...),
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        principal = _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            reviewer=body.get("reviewer"),
            require_role_header=True,
        )
        try:
            st = load_or_404(run_id, tenant)
            if is_v2_run(st):
                with store.review_transaction(run_id, tenant):
                    try:
                        updated = confirm_proposal(store, load_or_404(run_id, tenant), principal, body, a_policy)
                    except ReviewForbiddenError as exc:
                        return _handle_review_forbidden(None, exc)
                return ledger_view(updated, principal)
            rec = confirm_trusted_data(
                store,
                run_id,
                tenant,
                principal,
                body.get("field_name", ""),
                body.get("reason", ""),
                evidence_ref=body.get("evidence_ref"),
                policy=a_policy,
                evidence=body.get("evidence"),
                reviewer=body.get("reviewer"),
                supplier_id=body.get("supplier_id"),
            )
        except ReviewError as err:
            code = 404 if err.code == "not_found" else 400
            return JSONResponse({"detail": str(err), "code": err.code}, status_code=code)
        return redact_obj(rec)

    @app.post("/api/runs/{run_id}/feedback")
    def feedback(
        run_id: str,
        body: dict = Body(...),
        x_tenant_id: str | None = Header(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        principal = _resolve(
            tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
            reviewer=body.get("reviewer"),
            require_role_header=True,
        )
        try:
            rec = submit_feedback(
                store,
                run_id,
                tenant,
                principal,
                body.get("finding_id", ""),
                body.get("verdict", ""),
                body.get("note"),
                policy=a_policy,
                reviewer=body.get("reviewer"),
            )
        except ReviewError as err:
            code = 404 if err.code == "not_found" else 400
            return JSONResponse({"detail": str(err), "code": err.code}, status_code=code)
        return redact_obj(rec)

    @app.post("/api/runs/{run_id}/memory/{mem_id}/revoke")
    def revoke_memory_endpoint(run_id: str, mem_id: str, body: dict = Body(...),
                               principal: Principal = Depends(principal_dep), x_tenant_id: str | None = Header(None)):
        try:
            mem = revoke_memory(store, run_id, tenant_of(x_tenant_id), principal, mem_id,
                                body.get("reason"), body.get("reviewer"))
        except ReviewError as err:
            code = {"not_found": 404, "already_revoked": 409}.get(err.code, 400)
            return JSONResponse({"detail": str(err), "code": err.code}, status_code=code)
        return redact_obj(mem)

    @app.get("/api/runs/{run_id}/report", response_class=HTMLResponse)
    def report(
        run_id: str,
        x_tenant_id: str | None = Header(None),
        tenant: str | None = Query(None),
        x_principal_type: str | None = Header(None),
        x_role: str | None = Header(None),
        x_auth_token: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        d = run_detail(
            run_id,
            x_tenant_id=x_tenant_id or tenant,
            x_principal_type=x_principal_type,
            x_role=x_role,
            x_auth_token=x_auth_token,
            authorization=authorization,
        )
        return _report_html(d)

    @app.get("/api/demo/fixtures/{name}")
    def fixture(name: str):
        if a_policy.auth_mode == "strict":
            raise HTTPException(403, "demo fixtures are disabled in strict mode")
        if not re.fullmatch(r"case\d_[a-z_]+\.json", name):
            raise HTTPException(404)
        p = FIXTURES / name
        if not p.exists():
            raise HTTPException(404)
        return JSONResponse(
            json.loads(p.read_text(encoding="utf-8")),
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.post("/api/demo/seed")
    def seed_demo():
        if a_policy.auth_mode == "strict":
            raise HTTPException(403, "demo seed is disabled in strict mode")
        return _seed(engine, _record_harness_telemetry)

    if seed and a_policy.auth_mode != "strict":
        _seed(engine, _record_harness_telemetry)

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="ui")
    return app


def _seed(engine: Engine, on_seeded: Any | None = None) -> list[dict]:
    out = []
    for name in ("case1_clean.json", "case2_mismatch.json", "case3_beneficiary_change.json"):
        p = FIXTURES / name
        if p.exists():
            payload = json.loads(p.read_text(encoding="utf-8"))
            st = engine.run(payload)
            if on_seeded is not None:
                on_seeded(st, payload.get("tenant_id") or DEFAULT_TENANT, payload)
            out.append({"transaction_id": st["transaction_id"], "run_id": st["run_id"]})
    return out


def _report_html(d: dict) -> str:
    safe_d = redact_obj(d)

    def e(val: Any) -> str:
        return html.escape(redact_text(str(val or "")))

    dec = safe_d.get("decision") or {}
    rows = "".join(
        f"<tr><td>{e(f['rule_id'])}</td><td>{e(f['outcome'])}</td><td>{e(f['severity'])}</td>"
        f"<td>{e(f.get('subject') or '')}</td><td>{e(f['message'])}</td><td>{e(f.get('expected') or '')}</td>"
        f"<td>{e(f.get('actual') or '')}</td><td>{e(', '.join(x['doc_id'] + '@v' + str(x['doc_version']) + (' p' + str(x['page']) if x.get('page') else '') for x in f['evidence']))}</td></tr>"
        for f in dec.get("findings", [])
        if f["outcome"] != "pass"
    ) or "<tr><td colspan=8>No open findings.</td></tr>"
    revs = "".join(
        f"<li>{e(r['at'])} — {e(r['action'])} by {e(r['reviewer'])}: {e(r.get('note') or '')}</li>"
        for r in safe_d["approval"]["reviews"]
    ) or "<li>No review yet.</li>"
    checks = "".join(
        f"<li>{'☑' if c['done'] else '☐'} {e(c['step'])}{(' — ' + e(c['by'])) if c.get('by') else ''}</li>"
        for c in safe_d["checklist"]
    )
    passed = safe_d["counts"].get("pass", 0)
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>TradeGuard report {e(safe_d['transaction_id'])}</title>
<style>body{{font:13px/1.5 system-ui,sans-serif;margin:32px;color:#1b1f24}}h1{{font-size:20px;margin:0}}
table{{border-collapse:collapse;width:100%;margin:12px 0}}td,th{{border:1px solid #d7dbe0;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#f3f5f7}}.muted{{color:#5f6b7a}}</style></head><body>
<h1>TradeGuard pre-payment check — {e(safe_d['transaction_id'])}</h1>
<p class="muted">Run {e(safe_d['run_id'])} · {e(safe_d['created_at'])} · engine {e(safe_d.get('engine_version') or '')} · rules {e(safe_d.get('catalog_version') or '')}<br>
Context hash {html.escape(str(safe_d.get('context_hash') or ''))}</p>
<p><b>Readiness:</b> {e(safe_d['readiness_status'])} · <b>Run status:</b> {e(safe_d['status'])} · {passed} rules passed</p>
<h2>Open findings</h2><table><tr><th>Rule</th><th>Outcome</th><th>Severity</th><th>Subject</th><th>Finding</th><th>Expected</th><th>Actual</th><th>Source</th></tr>{rows}</table>
{('<h2>Independent verification</h2><ul>' + checks + '</ul>') if checks else ''}
<h2>Review log</h2><ul>{revs}</ul>
<p class="muted">Generated by TradeGuard AI. Decision support only: no payment was made by this system.</p>
</body></html>"""


app = None  # created by `serve`; tests call create_app()
