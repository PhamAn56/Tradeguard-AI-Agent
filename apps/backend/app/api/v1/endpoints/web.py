"""REST API + static UI for G01/G02.

Run:  python -m app serve --seed   (from apps/backend)     ->  http://127.0.0.1:8000

Tenant comes from the X-Tenant-Id header (demo default: t-harbourline). Real auth/RBAC is C01/H01.
"""

from __future__ import annotations

import copy
import html
import os
import json
import re
from pathlib import Path
from typing import Any, Optional

from fastapi import Body, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from pydantic import ValidationError

from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.providers.base import ModelProvider
from app.documents.extraction.cache import ExtractionCache
from app.documents.extraction.hybrid import default_extraction_provider
from app.domain.context_builder import ServerContextBuilder, compute_documents_hash
from app.domain.payment_request import IdempotencyConflictError, PaymentRequestService
from app.domain.trust_boundary import TrustedBoundaryError, validate_client_submission
from app.repositories.store import RunStore
from app.core.paths import STATIC_DIR, SYNTHETIC_DIR
from app.schemas.v2_contracts import PaymentRequestCreate
from app.services.batch import MAX_FILES, process_batch
from app.agents.resolution_agent.resolution import TASK_STATUSES, build_resolution
from app.services.review import ReviewError, approval_view, submit_review

STATIC = STATIC_DIR  # interim UI; the Next.js app in apps/frontend will replace it
FIXTURES = SYNTHETIC_DIR
DEFAULT_TENANT = "t-harbourline"
MAX_UPLOAD = 2 * 1024 * 1024
DOC_KEYS = ["po", "invoice", "packing_list", "bill_of_lading", "payment_instruction"]
DOC_LABEL = {"po": "Purchase Order", "invoice": "Commercial Invoice", "packing_list": "Packing List",
             "bill_of_lading": "Bill of Lading", "payment_instruction": "Payment Instruction"}
_SECRET_FIELDS = {"account_number", "new_account_number"}


def _mask(v: Any) -> Any:
    s = re.sub(r"[^0-9A-Za-z]", "", str(v or ""))
    return ("•" * max(len(s) - 4, 0)) + s[-4:] if s else v


def _redact(obj: Any) -> Any:
    """Account numbers never leave the API in full (data minimisation)."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _SECRET_FIELDS:
                out[k] = ({**v, "value": _mask(v.get("value"))} if isinstance(v, dict) else _mask(v))
            else:
                out[k] = _redact(v)
        return out
    if isinstance(obj, list):
        return [_redact(x) for x in obj]
    return obj


def create_app(
    db_path: str = "tradeguard.sqlite",
    seed: bool = False,
    extraction_provider: Optional[ModelProvider] = None,
) -> FastAPI:
    app = FastAPI(title="TradeGuard AI", version="1.0")
    store = RunStore(db_path)
    engine = Engine(store=store, registry=default_registry())
    pr_service = PaymentRequestService(store=store)
    ctx_builder = ServerContextBuilder(store=store)
    extraction_cache = ExtractionCache()
    if extraction_provider is not None:
        resolved_provider: Optional[ModelProvider] = extraction_provider
        provider_status = f"injected:{getattr(extraction_provider, 'model', 'custom')}"
    else:
        resolved_provider, provider_status = default_extraction_provider()
    app.state.engine = engine
    app.state.pr_service = pr_service
    app.state.extraction_cache = extraction_cache
    app.state.extraction_provider = resolved_provider
    app.state.extraction_provider_status = provider_status

    def tenant_of(x_tenant_id: Optional[str]) -> str:
        return (x_tenant_id or DEFAULT_TENANT).strip()

    def load_or_404(run_id: str, tenant: str) -> dict:
        st = store.load(run_id, tenant)
        if st is None:
            raise HTTPException(404, "run not found")
        return st

    def summary(st: dict) -> dict:
        ctx = st.get("context") or st.get("payload") or {}
        inv = ctx.get("invoice") or {}
        po = ctx.get("po") or {}
        val = lambda d, k: (d.get(k) or {}).get("value") if isinstance(d.get(k), dict) else d.get(k)  # noqa: E731
        d = st.get("decision") or {}
        return {
            "run_id": st["run_id"], "transaction_id": st["transaction_id"], "status": st["status"],
            "decision": d.get("status"), "counts": d.get("counts", {}),
            "open_findings": sum(1 for f in d.get("findings", []) if f["outcome"] != "pass" and f["severity"] != "info"),
            "supplier_id": ctx.get("supplier_id"), "po_number": val(po, "po_number"),
            "invoice_number": val(inv, "invoice_number"), "amount": val(inv, "total"),
            "currency": val(inv, "currency"), "created_at": st["created_at"],
            "supersedes": st.get("supersedes"), "errors": st.get("errors", []),
        }

    def run_payload(payload: dict, tenant: str, revision_of: Optional[str]) -> dict:
        if not isinstance(payload, dict):
            raise HTTPException(400, "body must be a JSON object")
        if payload.get("tenant_id") is not None and payload.get("tenant_id") != tenant:
            raise HTTPException(403, "payload tenant does not match your tenant")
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
            raise HTTPException(422, {"message": "run did not complete", "status": st["status"],
                                      "errors": st["errors"], "run_id": st["run_id"]})
        return {**summary(st), "deduplicated": bool(st.get("deduplicated"))}

    # ------------------------------------------------------------------ API
    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/transactions")
    def transactions(x_tenant_id: Optional[str] = Header(None)):
        tenant = tenant_of(x_tenant_id)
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
            s["runs"] = versions[tx]
            s["approval"] = approval_view(store, st)["last"]
            out.append(s)
        return sorted(out, key=lambda r: r["created_at"], reverse=True)

    @app.post("/api/runs")
    async def create_run(file: UploadFile = File(...), revision_of: Optional[str] = Query(None),
                         x_tenant_id: Optional[str] = Header(None)):
        name = (file.filename or "").lower()
        raw = await file.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "file larger than 2 MB")
        if not name.endswith(".json"):
            raise HTTPException(415, "This endpoint takes a transaction JSON. Send PDF/scan/Excel documents to "
                                     "/api/batches.")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise HTTPException(400, f"not valid JSON: {err}") from err
        return run_payload(payload, tenant_of(x_tenant_id), revision_of)

    @app.post("/api/batches")
    async def create_batch(files: list[UploadFile] = File(...), transaction_id: Optional[str] = Form(None),
                           revision_of: Optional[str] = Form(None), x_tenant_id: Optional[str] = Header(None)):
        tenant = tenant_of(x_tenant_id)
        if len(files) > MAX_FILES:
            raise HTTPException(413, f"at most {MAX_FILES} files per upload")
        blobs = []
        for f in files:
            data = await f.read(10 * 1024 * 1024 + 1)
            blobs.append((f.filename or "file", data))
        if revision_of and not store.list_runs(tenant, revision_of):
            raise HTTPException(404, "transaction to revise not found")
        job = process_batch(store, engine, tenant, blobs, transaction_id=(transaction_id or "").strip() or None,
                            revision_of=revision_of)
        if job["status"] != "done":
            return JSONResponse({"detail": job.get("error") or "upload failed", "job": job}, status_code=422)
        st = store.load(job["run_id"], tenant)
        return {**job, "run": summary(st)}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, x_tenant_id: Optional[str] = Header(None)):
        job = store.get_job(tenant_of(x_tenant_id), job_id)
        if not job:
            raise HTTPException(404, "job not found")
        return job

    @app.get("/api/files/{sha}")
    def get_file(sha: str, x_tenant_id: Optional[str] = Header(None), tenant: Optional[str] = Query(None)):
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise HTTPException(404)
        f = store.get_file(tenant_of(x_tenant_id or tenant), sha)
        if not f:
            raise HTTPException(404)
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", f["filename"] or "document")
        return Response(f["data"], media_type=f["mime"], headers={
            "Content-Disposition": f'inline; filename="{safe}"', "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"})

    @app.post("/api/runs/json")
    def create_run_json(payload: dict = Body(...), revision_of: Optional[str] = Query(None),
                        x_tenant_id: Optional[str] = Header(None)):
        return run_payload(payload, tenant_of(x_tenant_id), revision_of)

    # ---------------------------------------------- S1-03 Payment Request APIs
    @app.post("/api/payment-requests")
    def create_payment_request(
        body: dict = Body(...),
        x_tenant_id: Optional[str] = Header(None),
        x_actor_id: Optional[str] = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        try:
            req = PaymentRequestCreate.model_validate(body)
        except ValidationError as err:
            return JSONResponse(
                {"code": "trusted_boundary_violation", "detail": str(err), "errors": err.errors()},
                status_code=422,
            )
        actor = (x_actor_id or "ap.demo").strip() or "ap.demo"
        try:
            pr, meta, deduplicated = pr_service.create(tenant, req, created_by=actor)
        except IdempotencyConflictError as err:
            return JSONResponse({"code": err.code, "detail": err.message}, status_code=409)
        return {
            "payment_request": pr.model_dump(mode="json"),
            "server_context": _redact(meta.model_dump(mode="json")),
            "v2_readiness_status": meta.v2_readiness_status,
            "deduplicated": deduplicated,
        }

    @app.get("/api/payment-requests")
    def list_payment_requests(
        invoice_ref: Optional[str] = Query(None),
        x_tenant_id: Optional[str] = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        return [p.model_dump(mode="json") for p in pr_service.list(tenant, invoice_ref=invoice_ref)]

    @app.get("/api/payment-requests/{pr_id}")
    def get_payment_request(pr_id: str, x_tenant_id: Optional[str] = Header(None)):
        tenant = tenant_of(x_tenant_id)
        pr = pr_service.get(tenant, pr_id)
        if pr is None:
            raise HTTPException(404, "payment request not found")
        run_ctx = pr_service.latest_run_context(tenant, pr)
        meta = ctx_builder.inspect_payment_request_context(tenant, pr, run_context=run_ctx)
        return {
            "payment_request": pr.model_dump(mode="json"),
            "server_context": _redact(meta.model_dump(mode="json")),
            "v2_readiness_status": meta.v2_readiness_status,
        }

    @app.post("/api/payment-requests/{pr_id}/documents")
    async def upload_payment_request_documents(
        pr_id: str,
        files: list[UploadFile] = File(...),
        revision_of: Optional[str] = Form(None),
        x_tenant_id: Optional[str] = Header(None),
    ):
        tenant = tenant_of(x_tenant_id)
        pr = pr_service.get(tenant, pr_id)
        if pr is None:
            raise HTTPException(404, "payment request not found")
        if len(files) > MAX_FILES:
            raise HTTPException(413, f"at most {MAX_FILES} files per upload")
        blobs = []
        for f in files:
            data = await f.read(10 * 1024 * 1024 + 1)
            blobs.append((f.filename or "file", data))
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
        run_ctx = (st.get("context") or st.get("payload")) if st else None
        docs_hash = compute_documents_hash(run_ctx)
        updated_pr = pr_service.link_batch(
            tenant,
            pr_id,
            job_id=job["job_id"],
            run_id=job.get("run_id"),
            transaction_id=job.get("transaction_id"),
            documents_hash=docs_hash,
        )
        meta = ctx_builder.inspect_payment_request_context(tenant, updated_pr, run_context=run_ctx)
        return {
            "payment_request": updated_pr.model_dump(mode="json"),
            "server_context": _redact(meta.model_dump(mode="json")),
            "v2_readiness_status": meta.v2_readiness_status,
            "job": job,
            "run": summary(st) if st else None,
        }

    @app.get("/api/runs/{run_id}")
    def run_detail(run_id: str, x_tenant_id: Optional[str] = Header(None)):
        tenant = tenant_of(x_tenant_id)
        st = load_or_404(run_id, tenant)
        ctx = st.get("context") or {}
        docs = []
        files = (st.get("payload") or {}).get("_files") or {}
        for k in DOC_KEYS:
            if ctx.get(k):
                docs.append({"key": k, "label": DOC_LABEL[k], **_redact(ctx[k]),
                             "file": files.get(ctx[k]["doc_id"])})
        for sd in ctx.get("supporting_docs", []):
            docs.append({"key": "supporting", "label": sd.get("doc_type", "Document"), **sd})
        checklist = st.get("decision", {}).get("callback_checklist", [])
        cstate = store.checklist_state(run_id)
        history = [summary(h) for h in store.list_runs(tenant, st["transaction_id"])]
        return {
            **summary(st),
            "decision": _redact(st.get("decision")),
            "context_hash": st.get("context_hash"),
            "changed_docs": st.get("changed_docs", []),
            "docs": docs,
            "verified_beneficiary": _redact(ctx.get("verified_beneficiary")),
            "payment_terms": ctx.get("payment_terms"),
            "checklist": [{**c, **cstate.get(i, {"done": False})} for i, c in enumerate(checklist)],
            "approval": approval_view(store, st),
            "resolution": _redact(build_resolution(st, store.task_state(run_id))),
            "history": history,
            "trace": store.trace(run_id),
            "agent": _redact(st.get("agent_v2")),
            "engine_version": st.get("engine_version"),
            "catalog_version": st.get("catalog_version"),
        }

    # ---- V2 agent (S3-03). The deterministic decision above stays the gate; these
    # endpoints only add the agent's investigation and explanation.
    @app.post("/api/runs/{run_id}/evaluate")
    def evaluate_run(run_id: str, body: dict = Body(default={}), x_tenant_id: Optional[str] = Header(None)):
        from app.agents.runtime.service import evaluate  # noqa: PLC0415
        st = load_or_404(run_id, tenant_of(x_tenant_id))
        variant = (body or {}).get("variant", "v2")
        if variant not in ("v2", "v1_75"):
            raise HTTPException(400, "variant must be 'v2' or 'v1_75'")
        return _redact(evaluate(st, store, variant=variant))

    @app.get("/api/runs/{run_id}/agent")
    def agent_result(run_id: str, x_tenant_id: Optional[str] = Header(None)):
        st = load_or_404(run_id, tenant_of(x_tenant_id))
        return _redact(st.get("agent_v2") or {"ran": False, "reason": "not evaluated yet"})

    @app.get("/api/runs/{run_id}/explain")
    def explain_run(run_id: str, audience: str = Query("ap"), x_tenant_id: Optional[str] = Header(None)):
        from app.agents.runtime.explain import explain  # noqa: PLC0415
        if audience not in ("ap", "cfo"):
            raise HTTPException(400, "audience must be 'ap' or 'cfo'")
        return explain(load_or_404(run_id, tenant_of(x_tenant_id)), audience)

    @app.post("/api/runs/{run_id}/checklist/{idx}")
    def tick(run_id: str, idx: int, body: dict = Body(...), x_tenant_id: Optional[str] = Header(None)):
        st = load_or_404(run_id, tenant_of(x_tenant_id))
        steps = (st.get("decision") or {}).get("callback_checklist") or []
        if not 0 <= idx < len(steps):
            raise HTTPException(404, "no such checklist step")
        if st["status"] not in ("awaiting_review", "fix_requested"):
            raise HTTPException(409, f"run is {st['status']}")
        by = (body.get("by") or "").strip()
        if body.get("done") and not by:
            raise HTTPException(400, "say who completed the step")
        store.set_check(run_id, idx, bool(body.get("done")), by or None)
        store.add_step(run_id, "checklist", True, detail=f"step {idx + 1} {'done' if body.get('done') else 'reopened'}"
                                                         f"{' by ' + by if by else ''}")
        return {"ok": True}

    @app.post("/api/runs/{run_id}/tasks/{task_id:path}")
    def update_task(run_id: str, task_id: str, body: dict = Body(...), x_tenant_id: Optional[str] = Header(None)):
        st = load_or_404(run_id, tenant_of(x_tenant_id))
        if st["status"] not in ("awaiting_review", "fix_requested"):
            raise HTTPException(409, f"run is {st['status']}")
        tasks = {t["task_id"]: t for t in build_resolution(st)["tasks"]}
        if task_id not in tasks:
            raise HTTPException(404, "no such task")
        status = body.get("status")
        by = (body.get("by") or "").strip()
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
    def review(run_id: str, body: dict = Body(...), x_tenant_id: Optional[str] = Header(None)):
        try:
            rec = submit_review(store, run_id, tenant_of(x_tenant_id), body.get("action", ""),
                                body.get("reviewer", ""), body.get("note"), body.get("acknowledged") or [])
        except ReviewError as err:
            code = 404 if err.code == "not_found" else 409
            return JSONResponse({"detail": str(err), "code": err.code}, status_code=code)
        return rec

    @app.get("/api/runs/{run_id}/report", response_class=HTMLResponse)
    def report(run_id: str, x_tenant_id: Optional[str] = Header(None), tenant: Optional[str] = Query(None)):
        d = run_detail(run_id, x_tenant_id or tenant)
        return _report_html(d)

    @app.get("/api/demo/fixtures/{name}")
    def fixture(name: str):
        if not re.fullmatch(r"case\d_[a-z_]+\.json", name):
            raise HTTPException(404)
        p = FIXTURES / name
        if not p.exists():
            raise HTTPException(404)
        return JSONResponse(json.loads(p.read_text(encoding="utf-8")),
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/api/demo/seed")
    def seed_demo():
        return _seed(engine)

    if seed:
        _seed(engine)

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="ui")
    return app


def _seed(engine: Engine) -> list[dict]:
    out = []
    for name in ("case1_clean.json", "case2_mismatch.json", "case3_beneficiary_change.json"):
        p = FIXTURES / name
        if p.exists():
            st = engine.run(json.loads(p.read_text(encoding="utf-8")))
            out.append({"transaction_id": st["transaction_id"], "run_id": st["run_id"]})
    return out


def _report_html(d: dict) -> str:
    e = html.escape
    dec = d["decision"] or {}
    rows = "".join(
        f"<tr><td>{e(f['rule_id'])}</td><td>{e(f['outcome'])}</td><td>{e(f['severity'])}</td>"
        f"<td>{e(f.get('subject') or '')}</td><td>{e(f['message'])}</td><td>{e(str(f.get('expected') or ''))}</td>"
        f"<td>{e(str(f.get('actual') or ''))}</td><td>{e(', '.join(x['doc_id'] + '@v' + str(x['doc_version']) + (' p' + str(x['page']) if x.get('page') else '') for x in f['evidence']))}</td></tr>"
        for f in dec.get("findings", []) if f["outcome"] != "pass"
    ) or "<tr><td colspan=8>No open findings.</td></tr>"
    revs = "".join(f"<li>{e(r['at'])} — {e(r['action'])} by {e(r['reviewer'])}: {e(r['note'] or '')}</li>"
                   for r in d["approval"]["reviews"]) or "<li>No review yet.</li>"
    checks = "".join(f"<li>{'☑' if c['done'] else '☐'} {e(c['step'])}{(' — ' + e(c['by'])) if c.get('by') else ''}</li>"
                     for c in d["checklist"])
    passed = d["counts"].get("pass", 0)
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>TradeGuard report {e(d['transaction_id'])}</title>
<style>body{{font:13px/1.5 system-ui,sans-serif;margin:32px;color:#1b1f24}}h1{{font-size:20px;margin:0}}
table{{border-collapse:collapse;width:100%;margin:12px 0}}td,th{{border:1px solid #d7dbe0;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#f3f5f7}}.muted{{color:#5f6b7a}}</style></head><body>
<h1>TradeGuard pre-payment check — {e(d['transaction_id'])}</h1>
<p class="muted">Run {e(d['run_id'])} · {e(d['created_at'])} · engine {e(d['engine_version'] or '')} · rules {e(d['catalog_version'] or '')}<br>
Context hash {e(d['context_hash'] or '')}</p>
<p><b>Readiness:</b> {e(dec.get('status', ''))} · <b>Run status:</b> {e(d['status'])} · {passed} rules passed</p>
<h2>Open findings</h2><table><tr><th>Rule</th><th>Outcome</th><th>Severity</th><th>Subject</th><th>Finding</th><th>Expected</th><th>Actual</th><th>Source</th></tr>{rows}</table>
{('<h2>Independent verification</h2><ul>' + checks + '</ul>') if checks else ''}
<h2>Review log</h2><ul>{revs}</ul>
<p class="muted">Generated by TradeGuard AI. Decision support only: no payment was made by this system.</p>
</body></html>"""


app = None  # created by `serve`; tests call create_app()
