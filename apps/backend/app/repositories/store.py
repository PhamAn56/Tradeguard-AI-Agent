"""Persistence for runs, trace, reviews, files, documents, jobs and tasks.

Two backends behind one API:
  * SQLite  -- RunStore("tradeguard.sqlite") or ":memory:" (local / tests)
  * PostgreSQL -- RunStore("postgresql://user:pass@host:5432/db")  (C01, Docker)
SQL is written once with '?' placeholders and translated for PostgreSQL.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

from app.core.redaction import redact_obj, redact_text

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    run_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    transaction_id TEXT NOT NULL,
    context_hash TEXT,
    status TEXT NOT NULL,
    supersedes TEXT,
    state_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_runs_key ON runs(tenant_id, run_key);
CREATE INDEX IF NOT EXISTS ix_runs_tx ON runs(tenant_id, transaction_id, created_at);
CREATE TABLE IF NOT EXISTS steps (
    run_id TEXT NOT NULL, seq INTEGER NOT NULL, node TEXT NOT NULL, tool TEXT, attempt INTEGER,
    ok INTEGER NOT NULL, duration_ms INTEGER, detail TEXT, at TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS reviews (
    run_id TEXT NOT NULL, seq INTEGER NOT NULL, action TEXT NOT NULL, reviewer TEXT NOT NULL, note TEXT,
    context_hash TEXT NOT NULL, acknowledged TEXT, at TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS files (
    tenant_id TEXT NOT NULL, sha256 TEXT NOT NULL, mime TEXT NOT NULL, filename TEXT, data {BLOB} NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, sha256)
);
CREATE TABLE IF NOT EXISTS tx_documents (
    tenant_id TEXT NOT NULL, transaction_id TEXT NOT NULL, registry_json TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, transaction_id)
);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, status TEXT NOT NULL, detail_json TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    run_id TEXT NOT NULL, task_id TEXT NOT NULL, status TEXT NOT NULL, note TEXT, by_who TEXT, at TEXT NOT NULL,
    PRIMARY KEY (run_id, task_id)
);
CREATE TABLE IF NOT EXISTS checklist (
    run_id TEXT NOT NULL, idx INTEGER NOT NULL, done INTEGER NOT NULL, by_who TEXT, at TEXT NOT NULL,
    PRIMARY KEY (run_id, idx)
);
CREATE TABLE IF NOT EXISTS harness_audit (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    session_id TEXT,
    principal_type TEXT NOT NULL,
    role TEXT,
    actor_id TEXT,
    event_type TEXT NOT NULL,
    tool_name TEXT,
    allowed INTEGER NOT NULL,
    reason_code TEXT,
    duration_ms INTEGER NOT NULL,
    detail_json TEXT NOT NULL,
    at TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS approval_steps (
    run_id TEXT NOT NULL,
    step_no INTEGER NOT NULL,
    actor_id TEXT NOT NULL,
    role TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    decision TEXT NOT NULL,
    context_hash TEXT NOT NULL,
    note TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, step_no, context_hash)
);
CREATE TABLE IF NOT EXISTS trusted_confirmations (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    actor_id TEXT NOT NULL,
    role TEXT NOT NULL,
    reviewer TEXT,
    supplier_id TEXT,
    field_name TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_ref TEXT,
    evidence_json TEXT NOT NULL,
    context_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS review_feedback (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    finding_id TEXT NOT NULL,
    verdict TEXT NOT NULL,
    note TEXT,
    actor_id TEXT NOT NULL,
    role TEXT NOT NULL,
    reviewer TEXT,
    context_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class RunStore:
    def __init__(self, path: str = ":memory:"):
        self._lock = threading.RLock()
        self.pg = path.startswith(("postgresql://", "postgres://"))
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row

            self._db = psycopg.connect(path, autocommit=True, row_factory=dict_row)
            schema = _SCHEMA.replace("{BLOB}", "BYTEA")
        else:
            self._db = sqlite3.connect(path, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            schema = _SCHEMA.replace("{BLOB}", "BLOB")
        with self._lock:
            for stmt in [s.strip() for s in schema.split(";") if s.strip()]:
                self._db.execute(stmt)
            if not self.pg:
                self._db.commit()

    # ------------------------------------------------------------ plumbing
    def _q(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.pg else sql

    def _x(self, sql: str, args: tuple | list = ()):
        with self._lock:
            return self._db.execute(self._q(sql), tuple(args))

    def _one(self, sql: str, args: tuple | list = ()) -> Optional[dict]:
        with self._lock:
            r = self._x(sql, args).fetchone()
            return dict(r) if r is not None else None

    def _all(self, sql: str, args: tuple | list = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._x(sql, args).fetchall()]

    @contextmanager
    def _tx(self) -> Iterator[None]:
        with self._lock:
            if self.pg:
                with self._db.transaction():
                    yield
            else:
                with self._db:
                    yield

    def _next_seq(self, table: str, run_id: str) -> int:
        return int(self._one(f"SELECT COALESCE(MAX(seq),0)+1 AS n FROM {table} WHERE run_id=?", (run_id,))["n"])

    # ------------------------------------------------------------------ runs
    def save(self, state: dict[str, Any]) -> None:
        with self._tx():
            self._x(
                """INSERT INTO runs(run_id, run_key, tenant_id, transaction_id, context_hash, status,
                                    supersedes, state_json, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(run_id) DO UPDATE SET context_hash=excluded.context_hash,
                     run_key=excluded.run_key, status=excluded.status, supersedes=excluded.supersedes,
                     state_json=excluded.state_json, updated_at=excluded.updated_at""",
                (state["run_id"], state["run_key"], state["tenant_id"], state["transaction_id"],
                 state.get("context_hash"), state["status"], state.get("supersedes"),
                 json.dumps(state, default=str), state["created_at"], now()),
            )

    def load(self, run_id: str, tenant_id: str) -> Optional[dict[str, Any]]:
        r = self._one("SELECT state_json FROM runs WHERE run_id=? AND tenant_id=?", (run_id, tenant_id))
        return json.loads(r["state_json"]) if r else None

    def find_by_key(self, tenant_id: str, run_key: str, statuses: tuple[str, ...]) -> Optional[dict]:
        q = (f"SELECT state_json FROM runs WHERE tenant_id=? AND run_key=? AND status IN ({','.join('?' * len(statuses))}) "
             "ORDER BY created_at DESC LIMIT 1")
        r = self._one(q, (tenant_id, run_key, *statuses))
        return json.loads(r["state_json"]) if r else None

    def latest_for_transaction(self, tenant_id: str, transaction_id: str, exclude: str) -> Optional[dict]:
        r = self._one(
            """SELECT state_json FROM runs WHERE tenant_id=? AND transaction_id=? AND run_id<>?
               AND status NOT IN ('superseded') ORDER BY created_at DESC LIMIT 1""",
            (tenant_id, transaction_id, exclude))
        return json.loads(r["state_json"]) if r else None

    def set_status(self, run_id: str, status: str) -> None:
        with self._tx():
            r = self._one("SELECT state_json FROM runs WHERE run_id=?", (run_id,))
            st = json.loads(r["state_json"])
            st["status"] = status
            self._x("UPDATE runs SET status=?, state_json=?, updated_at=? WHERE run_id=?",
                    (status, json.dumps(st, default=str), now(), run_id))

    def list_runs(self, tenant_id: str, transaction_id: str | None = None) -> list[dict[str, Any]]:
        q, args = "SELECT state_json FROM runs WHERE tenant_id=?", [tenant_id]
        if transaction_id:
            q += " AND transaction_id=?"
            args.append(transaction_id)
        return [json.loads(r["state_json"]) for r in self._all(q + " ORDER BY created_at DESC", args)]

    # ----------------------------------------------------------------- trace
    def add_step(self, run_id: str, node: str, ok: bool, tool: str | None = None, attempt: int | None = None,
                 duration_ms: int | None = None, detail: str | None = None) -> None:
        with self._tx():
            self._x("INSERT INTO steps VALUES (?,?,?,?,?,?,?,?,?)",
                    (run_id, self._next_seq("steps", run_id), node, tool, attempt, int(ok), duration_ms, detail, now()))

    def trace(self, run_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM steps WHERE run_id=? ORDER BY seq", (run_id,))

    # --------------------------------------------------------------- reviews
    def add_review(self, run_id: str, action: str, reviewer: str, note: str | None, context_hash: str,
                   acknowledged: list[str]) -> dict[str, Any]:
        at = now()
        with self._tx():
            seq = self._next_seq("reviews", run_id)
            self._x("INSERT INTO reviews VALUES (?,?,?,?,?,?,?,?)",
                    (run_id, seq, action, reviewer, note, context_hash, json.dumps(acknowledged), at))
        return {"seq": seq, "action": action, "reviewer": reviewer, "note": note, "context_hash": context_hash,
                "acknowledged": acknowledged, "at": at}

    def reviews(self, run_id: str) -> list[dict[str, Any]]:
        out = self._all("SELECT * FROM reviews WHERE run_id=? ORDER BY seq", (run_id,))
        for d in out:
            d["acknowledged"] = json.loads(d["acknowledged"] or "[]")
        return out

    # ---------------------------------------------------------- files / docs
    def put_file(self, tenant_id: str, sha: str, mime: str, filename: str, data: bytes) -> None:
        with self._tx():
            self._x("INSERT INTO files VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                    (tenant_id, sha, mime, filename, data, now()))

    def get_file(self, tenant_id: str, sha: str) -> Optional[dict[str, Any]]:
        r = self._one("SELECT mime, filename, data FROM files WHERE tenant_id=? AND sha256=?", (tenant_id, sha))
        if r:
            r["data"] = bytes(r["data"])
        return r

    def get_registry(self, tenant_id: str, transaction_id: str) -> dict:
        r = self._one("SELECT registry_json FROM tx_documents WHERE tenant_id=? AND transaction_id=?",
                      (tenant_id, transaction_id))
        return json.loads(r["registry_json"]) if r else {}

    def put_registry(self, tenant_id: str, transaction_id: str, registry: dict) -> None:
        with self._tx():
            self._x("INSERT INTO tx_documents VALUES (?,?,?,?) ON CONFLICT(tenant_id, transaction_id) DO UPDATE SET "
                    "registry_json=excluded.registry_json, updated_at=excluded.updated_at",
                    (tenant_id, transaction_id, json.dumps(registry, default=str), now()))

    def save_job(self, job: dict) -> None:
        with self._tx():
            self._x("INSERT INTO jobs VALUES (?,?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET status=excluded.status, "
                    "detail_json=excluded.detail_json, updated_at=excluded.updated_at",
                    (job["job_id"], job["tenant_id"], job["status"], json.dumps(job, default=str),
                     job["created_at"], now()))

    def get_job(self, tenant_id: str, job_id: str) -> Optional[dict]:
        r = self._one("SELECT detail_json FROM jobs WHERE job_id=? AND tenant_id=?", (job_id, tenant_id))
        return json.loads(r["detail_json"]) if r else None

    # ----------------------------------------------------------------- tasks
    def set_task(self, run_id: str, task_id: str, status: str, note: str | None, by: str | None) -> None:
        with self._tx():
            self._x("INSERT INTO tasks VALUES (?,?,?,?,?,?) ON CONFLICT(run_id, task_id) DO UPDATE SET "
                    "status=excluded.status, note=excluded.note, by_who=excluded.by_who, at=excluded.at",
                    (run_id, task_id, status, note, by, now()))

    def task_state(self, run_id: str) -> dict[str, dict]:
        return {r["task_id"]: {"status": r["status"], "note": r["note"], "by": r["by_who"], "at": r["at"]}
                for r in self._all("SELECT * FROM tasks WHERE run_id=?", (run_id,))}

    # ------------------------------------------------------------- checklist
    def set_check(self, run_id: str, idx: int, done: bool, by: str | None) -> None:
        with self._tx():
            self._x("INSERT INTO checklist VALUES (?,?,?,?,?) ON CONFLICT(run_id, idx) DO UPDATE SET "
                    "done=excluded.done, by_who=excluded.by_who, at=excluded.at",
                    (run_id, idx, int(done), by, now()))

    def checklist_state(self, run_id: str) -> dict[int, dict[str, Any]]:
        return {r["idx"]: {"done": bool(r["done"]), "by": r["by_who"], "at": r["at"]}
                for r in self._all("SELECT * FROM checklist WHERE run_id=?", (run_id,))}

    # ------------------------------------------------- S2 tenant ownership
    def _require_run_tenant(self, run_id: str, tenant_id: str) -> None:
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("tenant_id must be a non-empty string")
        if self.load(run_id, tenant_id) is None:
            raise PermissionError(f"Run {run_id!r} not accessible for tenant {tenant_id!r}")

    # -------------------------------------------------------- harness_audit
    def add_harness_audit(
        self,
        run_id: str,
        event: dict[str, Any],
        *,
        tenant_id: str,
    ) -> dict[str, Any]:
        self._require_run_tenant(run_id, tenant_id)
        safe_event = redact_obj(dict(event))
        detail = safe_event.get("detail")
        if detail is None:
            detail = {}
        session_id = safe_event.get("session_id")
        principal_type = str(safe_event.get("principal_type") or "agent")
        role = safe_event.get("role")
        actor_id = safe_event.get("actor_id")
        event_type = str(safe_event.get("event_type") or "event")
        tool_name = safe_event.get("tool_name")
        allowed = bool(safe_event.get("allowed", True))
        reason_code = safe_event.get("reason_code")
        duration_ms = int(safe_event.get("duration_ms") or 0)
        at = str(safe_event.get("at") or now())

        with self._tx():
            seq = self._next_seq("harness_audit", run_id)
            self._x(
                "INSERT INTO harness_audit VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    seq,
                    session_id,
                    principal_type,
                    role,
                    actor_id,
                    event_type,
                    tool_name,
                    int(allowed),
                    reason_code,
                    duration_ms,
                    json.dumps(detail, default=str),
                    at,
                ),
            )
        return {
            "run_id": run_id,
            "seq": seq,
            "session_id": session_id,
            "principal_type": principal_type,
            "role": role,
            "actor_id": actor_id,
            "event_type": event_type,
            "tool_name": tool_name,
            "allowed": allowed,
            "reason_code": reason_code,
            "duration_ms": duration_ms,
            "detail": detail,
            "at": at,
        }

    def list_harness_audit(
        self,
        run_id: str,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        self._require_run_tenant(run_id, tenant_id)
        rows = self._all("SELECT * FROM harness_audit WHERE run_id=? ORDER BY seq", (run_id,))
        for r in rows:
            r["allowed"] = bool(r["allowed"])
            r["detail"] = json.loads(r.pop("detail_json") or "{}")
        return rows

    # ------------------------------------------------------- approval_steps
    def add_approval_step(
        self,
        run_id: str,
        *,
        tenant_id: str,
        step_no: int,
        actor_id: str,
        role: str,
        reviewer: str,
        context_hash: str,
        decision: str = "approve",
        note: Optional[str] = None,
        status: str = "active",
    ) -> dict[str, Any]:
        self._require_run_tenant(run_id, tenant_id)
        if step_no < 1:
            raise ValueError("step_no must be >= 1")
        if status not in ("active", "invalidated"):
            raise ValueError(f"Invalid approval step status: {status!r}")
        safe_note = redact_text(note) if note is not None else None
        created_at = now()
        with self._tx():
            existing = self._one(
                "SELECT status FROM approval_steps WHERE run_id=? AND step_no=? AND context_hash=?",
                (run_id, int(step_no), context_hash),
            )
            if existing is not None:
                if existing["status"] == "invalidated":
                    self._x(
                        """UPDATE approval_steps
                           SET actor_id=?, role=?, reviewer=?, decision=?,
                               note=?, status=?, created_at=?
                           WHERE run_id=? AND step_no=? AND context_hash=?""",
                        (
                            actor_id,
                            role,
                            reviewer,
                            decision,
                            safe_note,
                            status,
                            created_at,
                            run_id,
                            int(step_no),
                            context_hash,
                        ),
                    )
                else:
                    raise sqlite3.IntegrityError(
                        f"Active approval step already exists for run={run_id!r}, "
                        f"step_no={step_no}, context_hash={context_hash!r}"
                    )
            else:
                self._x(
                    """INSERT INTO approval_steps(
                           run_id, step_no, actor_id, role, reviewer, decision,
                           context_hash, note, status, created_at
                       ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        run_id,
                        int(step_no),
                        actor_id,
                        role,
                        reviewer,
                        decision,
                        context_hash,
                        safe_note,
                        status,
                        created_at,
                    ),
                )
        return {
            "run_id": run_id,
            "step_no": int(step_no),
            "actor_id": actor_id,
            "role": role,
            "reviewer": reviewer,
            "decision": decision,
            "context_hash": context_hash,
            "note": safe_note,
            "status": status,
            "created_at": created_at,
        }

    def list_approval_steps(
        self,
        run_id: str,
        tenant_id: str,
        *,
        active_only: bool = False,
        context_hash: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        self._require_run_tenant(run_id, tenant_id)
        sql = "SELECT * FROM approval_steps WHERE run_id=?"
        args: list[Any] = [run_id]
        if active_only:
            sql += " AND status='active'"
        if context_hash is not None:
            sql += " AND context_hash=?"
            args.append(context_hash)
        sql += " ORDER BY step_no, created_at"
        return self._all(sql, args)

    def invalidate_approval_steps(
        self,
        run_id: str,
        tenant_id: str,
        *,
        except_context_hash: Optional[str] = None,
    ) -> int:
        self._require_run_tenant(run_id, tenant_id)
        with self._tx():
            if except_context_hash is not None:
                cur = self._x(
                    "UPDATE approval_steps SET status='invalidated' "
                    "WHERE run_id=? AND status='active' AND context_hash<>?",
                    (run_id, except_context_hash),
                )
            else:
                cur = self._x(
                    "UPDATE approval_steps SET status='invalidated' "
                    "WHERE run_id=? AND status='active'",
                    (run_id,),
                )
            return int(cur.rowcount or 0)

    # ------------------------------------------------ trusted_confirmations
    def add_trusted_confirmation(
        self,
        run_id: str,
        *,
        tenant_id: str,
        actor_id: str,
        role: str,
        field_name: str,
        reason: str,
        context_hash: str,
        evidence_ref: Optional[str] = None,
        evidence: Optional[dict[str, Any]] = None,
        reviewer: Optional[str] = None,
        supplier_id: Optional[str] = None,
    ) -> dict[str, Any]:
        self._require_run_tenant(run_id, tenant_id)
        safe_evidence = redact_obj(evidence or {})
        safe_reason = redact_obj(reason)
        safe_evidence_ref = redact_obj(evidence_ref) if evidence_ref is not None else None
        created_at = now()
        with self._tx():
            seq = self._next_seq("trusted_confirmations", run_id)
            self._x(
                "INSERT INTO trusted_confirmations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    seq,
                    actor_id,
                    role,
                    reviewer,
                    supplier_id,
                    field_name,
                    safe_reason,
                    safe_evidence_ref,
                    json.dumps(safe_evidence, default=str),
                    context_hash,
                    created_at,
                ),
            )
        return {
            "run_id": run_id,
            "seq": seq,
            "actor_id": actor_id,
            "role": role,
            "reviewer": reviewer,
            "supplier_id": supplier_id,
            "field_name": field_name,
            "reason": safe_reason,
            "evidence_ref": safe_evidence_ref,
            "evidence": safe_evidence,
            "context_hash": context_hash,
            "created_at": created_at,
        }

    def list_trusted_confirmations(
        self,
        run_id: str,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        self._require_run_tenant(run_id, tenant_id)
        rows = self._all(
            "SELECT * FROM trusted_confirmations WHERE run_id=? ORDER BY seq",
            (run_id,),
        )
        for r in rows:
            r["evidence"] = json.loads(r.pop("evidence_json") or "{}")
        return rows

    # ------------------------------------------------------ review_feedback
    def add_review_feedback(
        self,
        run_id: str,
        *,
        tenant_id: str,
        finding_id: str,
        verdict: str,
        actor_id: str,
        role: str,
        context_hash: str,
        note: Optional[str] = None,
        reviewer: Optional[str] = None,
    ) -> dict[str, Any]:
        self._require_run_tenant(run_id, tenant_id)
        safe_note = redact_text(note) if note is not None else None
        created_at = now()
        with self._tx():
            seq = self._next_seq("review_feedback", run_id)
            self._x(
                "INSERT INTO review_feedback VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    seq,
                    finding_id,
                    verdict,
                    safe_note,
                    actor_id,
                    role,
                    reviewer,
                    context_hash,
                    created_at,
                ),
            )
        return {
            "run_id": run_id,
            "seq": seq,
            "finding_id": finding_id,
            "verdict": verdict,
            "note": safe_note,
            "actor_id": actor_id,
            "role": role,
            "reviewer": reviewer,
            "context_hash": context_hash,
            "created_at": created_at,
        }

    def list_review_feedback(
        self,
        run_id: str,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        self._require_run_tenant(run_id, tenant_id)
        return self._all(
            "SELECT * FROM review_feedback WHERE run_id=? ORDER BY seq",
            (run_id,),
        )
