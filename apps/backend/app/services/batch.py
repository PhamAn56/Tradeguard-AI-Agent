"""C02 -- upload batch -> job -> extract (D01) -> assemble (D02) -> Core Agent (F01).

Idempotent: the same files for the same transaction return the same job.
Each file is checked by its bytes (not its name), size-limited, stored once per tenant by hash.
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any, Optional

from app.agents.orchestrator.graph import Engine
from app.agents.providers.base import ModelProvider
from app.documents.extraction.cache import ExtractionCache
from app.documents.extraction.extract import MAX_BYTES, UnsupportedFile, extract, sniff
from app.documents.extraction.hybrid import extract_hybrid
from app.documents.normalization.assemble import AssemblyError, assemble, load_master
from app.repositories.store import RunStore, now

MIME = {"pdf": "application/pdf", "png": "image/png", "jpeg": "image/jpeg",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
MAX_FILES = 12


def process_batch(store: RunStore, engine: Engine, tenant_id: str, files: list[tuple[str, bytes]],
                  transaction_id: Optional[str] = None, revision_of: Optional[str] = None,
                  master_dir: Optional[Path] = None,
                  payment_request: Optional[dict[str, Any]] = None,
                  server_context_meta: Optional[dict[str, Any]] = None,
                  use_hybrid: bool = False,
                  provider: Optional[ModelProvider] = None,
                  extraction_cache: Optional[ExtractionCache] = None) -> dict:
    if not files:
        raise ValueError("no files")
    if len(files) > MAX_FILES:
        raise ValueError(f"at most {MAX_FILES} files per batch")
    tx_hint = revision_of or transaction_id
    shas = sorted(hashlib.sha256(b).hexdigest() for _, b in files)
    job_id = "job_" + hashlib.sha256(f"{tenant_id}|{tx_hint}|{'|'.join(shas)}".encode()).hexdigest()[:16]
    existing = store.get_job(tenant_id, job_id)
    if existing and existing["status"] == "done":
        return {**existing, "deduplicated": True}

    job = {"job_id": job_id, "tenant_id": tenant_id, "status": "processing", "created_at": now(),
           "files": [], "run_id": None, "transaction_id": tx_hint, "error": None}
    store.save_job(job)
    extracted, file_errors, extraction_telemetry = [], [], []
    for name, data in files:
        safe = Path(name or "file").name[-120:]
        try:
            if len(data) > MAX_BYTES:
                raise UnsupportedFile("file larger than 10 MB")
            kind = sniff(data)
            if use_hybrid:
                hres = extract_hybrid(
                    data,
                    safe,
                    tenant_id=tenant_id,
                    provider=provider,
                    cache=extraction_cache,
                    enforce_grounding=True,
                )
                ex = hres.extracted
                extraction_telemetry.append(
                    {
                        "filename": safe,
                        "sha256": ex["sha256"],
                        "doc_type": ex.get("doc_type"),
                        "source_mode": hres.source_mode,
                        "fallback_triggered": hres.fallback_triggered,
                        "fallback_reasons": hres.fallback_reasons,
                        "cache_hit": hres.cache_hit,
                        "needs_human_review": hres.needs_human_review,
                        "tokens_in": hres.tokens_in,
                        "tokens_out": hres.tokens_out,
                        "estimated_cost_usd": str(hres.estimated_cost_usd),
                        "latency_ms": hres.latency_ms,
                        "provider_error": hres.provider_error,
                        "grounded_count": sum(1 for g in hres.grounded_fields if g.grounded),
                        "abstained_count": sum(1 for g in hres.grounded_fields if g.abstained),
                    }
                )
            else:
                ex = extract(data, safe)
            store.put_file(tenant_id, ex["sha256"], MIME[kind], safe, data)
            extracted.append(ex)
        except UnsupportedFile as err:
            file_errors.append({"filename": safe, "status": "rejected", "message": str(err)})
        except Exception as err:  # noqa: BLE001 -- one bad file must not sink the batch
            file_errors.append({"filename": safe, "status": "error", "message": f"could not read ({type(err).__name__})"})

    if not extracted:
        job.update(status="failed", files=file_errors, error="no readable documents in this upload")
        store.save_job(job)
        return job

    try:
        master = load_master(tenant_id, master_dir)
        prev = store.get_registry(tenant_id, tx_hint) if tx_hint else {}
        ctx, registry, report = assemble(extracted, tenant_id, master, previous=prev, transaction_id=tx_hint)
        if not tx_hint:  # a later batch for a transaction we already know = continuation / revision
            known = store.get_registry(tenant_id, ctx["transaction_id"])
            if known:
                ctx, registry, report = assemble(extracted, tenant_id, master, previous=known,
                                                 transaction_id=ctx["transaction_id"])
    except AssemblyError as err:
        job.update(status="failed", files=file_errors, error=str(err))
        store.save_job(job)
        return job

    if payment_request is not None:
        ctx["_payment_request"] = payment_request
    if server_context_meta is not None:
        ctx["_server_context"] = server_context_meta
    if extraction_telemetry:
        ctx["_extraction_telemetry"] = extraction_telemetry
    store.put_registry(tenant_id, ctx["transaction_id"], registry)
    st = engine.run(ctx)
    job.update(status="done" if st["status"] not in ("failed", "rejected") else "failed",
               files=report + file_errors, run_id=st["run_id"], transaction_id=ctx["transaction_id"],
               extraction_telemetry=extraction_telemetry,
               error=None if st["status"] not in ("failed", "rejected") else "; ".join(
                   e["error"].splitlines()[0] for e in st.get("errors", [])))
    store.save_job(job)
    return job


def new_id() -> str:
    return uuid.uuid4().hex
