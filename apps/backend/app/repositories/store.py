"""Persistence for runs, trace, reviews, files, documents, jobs and tasks.

Two backends behind one API:
  * SQLite  -- RunStore("tradeguard.sqlite") or ":memory:" (local / tests)
  * PostgreSQL -- RunStore("postgresql://user:pass@host:5432/db")  (C01, Docker)
SQL is written once with '?' placeholders and translated for PostgreSQL.
"""

from __future__ import annotations

import json
import logging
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
CREATE TABLE IF NOT EXISTS experience_memory (
    mem_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    supplier_id TEXT NOT NULL,
    status TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS waiver_revocations (
    run_id TEXT NOT NULL, seq INTEGER NOT NULL, revoked_at TEXT NOT NULL,
    revoked_by TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(run_id, seq)
);
CREATE TABLE IF NOT EXISTS waivers (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    finding_key TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    role TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_ref TEXT NOT NULL,
    context_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS payment_requests (
    pr_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    idempotency_key TEXT,
    transaction_id TEXT,
    supplier_id TEXT NOT NULL,
    invoice_ref TEXT NOT NULL,
    invoice_ref_norm TEXT,
    amount TEXT NOT NULL,
    currency TEXT NOT NULL,
    due_basis TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pr_tenant_idem ON payment_requests(tenant_id, idempotency_key);
CREATE INDEX IF NOT EXISTS ix_pr_tenant_inv ON payment_requests(tenant_id, invoice_ref);
CREATE TABLE IF NOT EXISTS payment_history (
    tenant_id TEXT NOT NULL,
    supplier_id TEXT NOT NULL,
    invoice_ref TEXT NOT NULL,
    currency TEXT NOT NULL,
    status TEXT NOT NULL,
    entries_json TEXT NOT NULL,
    source TEXT,
    confirmed_by TEXT,
    confirmed_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, supplier_id, invoice_ref, currency)
);
"""


logger = logging.getLogger(__name__)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class RunStore:
    def __init__(self, path: str = ":memory:"):
        self._lock = threading.RLock()
        self.idempotency_index_error: Optional[str] = None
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
            self._ensure_migrations()
            if not self.pg:
                self._db.commit()

    def _ensure_migrations(self) -> None:
        """Additive, non-destructive column migrations & safe backfill for SQLite/PostgreSQL DBs."""
        from app.engines.normalize import norm_code

        if self.pg:
            self._db.execute("ALTER TABLE payment_requests ADD COLUMN IF NOT EXISTS invoice_ref_norm TEXT")
            self._db.execute(
                "CREATE INDEX IF NOT EXISTS ix_pr_tenant_sup_inv_norm "
                "ON payment_requests(tenant_id, supplier_id, invoice_ref_norm)"
            )
            self._db.execute("ALTER TABLE payment_history ADD COLUMN IF NOT EXISTS source TEXT")
        else:
            pr_cols = {r["name"] for r in self._db.execute("PRAGMA table_info(payment_requests)").fetchall()}
            if "invoice_ref_norm" not in pr_cols:
                self._db.execute("ALTER TABLE payment_requests ADD COLUMN invoice_ref_norm TEXT")
            self._db.execute(
                "CREATE INDEX IF NOT EXISTS ix_pr_tenant_sup_inv_norm "
                "ON payment_requests(tenant_id, supplier_id, invoice_ref_norm)"
            )
            ph_cols = {r["name"] for r in self._db.execute("PRAGMA table_info(payment_history)").fetchall()}
            if "source" not in ph_cols:
                self._db.execute("ALTER TABLE payment_history ADD COLUMN source TEXT")

        # Non-destructive backfill of invoice_ref_norm for legacy payment_requests rows (NULL only)
        missing_norm = self._db.execute(
            self._q("SELECT pr_id, invoice_ref FROM payment_requests WHERE invoice_ref_norm IS NULL")
        ).fetchall()
        for row in missing_norm:
            pr_id = row["pr_id"]
            inv_norm = norm_code(row["invoice_ref"])
            self._db.execute(
                self._q("UPDATE payment_requests SET invoice_ref_norm=? WHERE pr_id=?"),
                (inv_norm, pr_id),
            )

        # Enforce idempotency uniqueness at DB level (SQLite & PostgreSQL partial unique index).
        # Do NOT silently swallow exceptions or auto-delete legacy duplicates; switch to fail-closed mode.
        dups = self._db.execute(
            """SELECT tenant_id, idempotency_key, COUNT(*) AS cnt
               FROM payment_requests
               WHERE idempotency_key IS NOT NULL
               GROUP BY tenant_id, idempotency_key
               HAVING COUNT(*) > 1"""
        ).fetchall()
        if dups:
            dup_desc = ", ".join(
                f"(tenant={r['tenant_id']}, key={r['idempotency_key']}, count={r['cnt']})"
                for r in dups[:5]
            )
            self.idempotency_index_error = (
                "Cannot enforce unique index ux_pr_tenant_idem due to legacy duplicate "
                f"idempotency keys in payment_requests: {dup_desc}. "
                "Payment Request creation is fail-closed until duplicates are manually resolved."
            )
            logger.error(self.idempotency_index_error)
            return

        self._db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_pr_tenant_idem "
            "ON payment_requests(tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL"
        )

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
            if getattr(self, "_review_transaction", False):
                yield
            elif self.pg:
                with self._db.transaction():
                    yield
            else:
                with self._db:
                    yield

    def _pg_invoice_lock(self, tenant_id: str, supplier_id: Optional[str], invoice_ref: Optional[str]) -> None:
        """PostgreSQL transaction-scoped advisory lock per (tenant, supplier, normalized invoice).

        Closes the READ COMMITTED cross-table window where ``SELECT ... FOR UPDATE`` on ``runs``
        alone would not serialize concurrent writes to ``payment_history`` or competing
        ``payment_requests`` rows. No-op on SQLite (which serializes via ``BEGIN IMMEDIATE``).
        """
        if not self.pg or not supplier_id or not invoice_ref:
            return
        from app.engines.normalize import norm_code

        key = f"tg:inv:{tenant_id.strip()}:{supplier_id.strip()}:{norm_code(invoice_ref)}"
        self._x("SELECT pg_advisory_xact_lock(hashtext(?))", (key,))

    @contextmanager
    def review_transaction(self, run_id: str, tenant: str):
        """Serialize short review writes across connections, including nested store calls."""
        with self._tx():
            if self.pg:
                row = self._one(
                    "SELECT state_json FROM runs WHERE run_id=? AND tenant_id=? FOR UPDATE",
                    (run_id, tenant),
                )
                if row and row.get("state_json"):
                    st_pr = ((json.loads(row["state_json"]).get("payload") or {}).get("_payment_request") or {})
                    if isinstance(st_pr, dict):
                        self._pg_invoice_lock(tenant, st_pr.get("supplier_id"), st_pr.get("invoice_ref"))
            elif not self._db.in_transaction:
                self._x("BEGIN IMMEDIATE")
            self._review_transaction = True
            try:
                yield
            finally:
                self._review_transaction = False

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

    def set_status(self, run_id: str, status: str, *, expected_context_hash: Optional[str] = None) -> bool:
        """Write the run status. With ``expected_context_hash`` the write is conditional (CAS): it happens only
        if the stored snapshot is still that one, checked in the same UPDATE, so a revision saved by another
        connection between the checks and this write makes it a no-op (returns False) on SQLite and PostgreSQL."""
        with self._tx():
            r = self._one("SELECT state_json FROM runs WHERE run_id=?", (run_id,))
            st = json.loads(r["state_json"])
            st["status"] = status
            sql, args = "UPDATE runs SET status=?, state_json=?, updated_at=? WHERE run_id=?", [
                status, json.dumps(st, default=str), now(), run_id]
            if expected_context_hash is not None:
                sql += " AND context_hash=?"
                args.append(expected_context_hash)
            return int(self._x(sql, args).rowcount or 0) == 1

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

    # ------------------------------------------------- S2-04 waivers (separate from approval)
    def add_waiver(self, run_id: str, *, tenant_id: str, finding_key: str, rule_id: str, actor_id: str,
                   role: str, reason: str, evidence_ref: str, context_hash: str,
                   expires_at: str) -> dict[str, Any]:
        self._require_run_tenant(run_id, tenant_id)
        rec = {"run_id": run_id, "finding_key": finding_key, "rule_id": rule_id, "actor_id": actor_id,
               "role": role, "reason": redact_text(reason), "evidence_ref": redact_text(evidence_ref),
               "context_hash": context_hash, "expires_at": expires_at, "created_at": now()}
        with self._tx():
            rec["seq"] = self._next_seq("waivers", run_id)
            self._x("INSERT INTO waivers(run_id, seq, finding_key, rule_id, actor_id, role, reason, evidence_ref, "
                    "context_hash, expires_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    tuple(rec[k] for k in ("run_id", "seq", "finding_key", "rule_id", "actor_id", "role", "reason",
                                           "evidence_ref", "context_hash", "expires_at", "created_at")))
        return rec

    def list_waivers(self, run_id: str, tenant_id: str) -> list[dict[str, Any]]:
        self._require_run_tenant(run_id, tenant_id)
        return self._all("SELECT w.*, r.revoked_at, r.revoked_by FROM waivers w LEFT JOIN waiver_revocations r USING(run_id,seq) WHERE w.run_id=? ORDER BY w.seq", (run_id,))

    # ------------------------------------------------- payment requests (S1-03 / S4-04 unified)
    def save_payment_request(self, pr: dict[str, Any]) -> None:
        from app.engines.normalize import norm_code

        if self.idempotency_index_error:
            raise RuntimeError(self.idempotency_index_error)

        ts = now()
        inv_norm = pr.get("invoice_ref_norm") or norm_code(pr["invoice_ref"])
        with self._tx():
            existing_owner = self._one(
                "SELECT tenant_id FROM payment_requests WHERE pr_id=?",
                (pr["id"],),
            )
            if existing_owner is not None and existing_owner["tenant_id"] != pr["tenant_id"]:
                raise PermissionError(
                    f"cross-tenant overwrite refused for payment request '{pr['id']}'"
                )
            self._pg_invoice_lock(pr["tenant_id"], pr.get("supplier_id"), pr.get("invoice_ref"))
            self._x(
                """INSERT INTO payment_requests(
                       pr_id, tenant_id, idempotency_key, transaction_id, supplier_id,
                       invoice_ref, invoice_ref_norm, amount, currency, due_basis,
                       detail_json, created_at, updated_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(pr_id) DO UPDATE SET
                       transaction_id=excluded.transaction_id,
                       invoice_ref_norm=excluded.invoice_ref_norm,
                       detail_json=excluded.detail_json,
                       updated_at=excluded.updated_at
                   WHERE payment_requests.tenant_id = excluded.tenant_id""",
                (
                    pr["id"],
                    pr["tenant_id"],
                    pr.get("idempotency_key"),
                    pr.get("transaction_id"),
                    pr["supplier_id"],
                    pr["invoice_ref"],
                    inv_norm,
                    str(pr["amount"]),
                    pr["currency"],
                    pr["due_basis"],
                    json.dumps(pr, default=str),
                    str(pr["created_at"]),
                    ts,
                ),
            )

    def get_payment_request(self, tenant_id: str, pr_id: str) -> Optional[dict[str, Any]]:
        r = self._one(
            "SELECT detail_json FROM payment_requests WHERE tenant_id=? AND pr_id=?",
            (tenant_id, pr_id),
        )
        return json.loads(r["detail_json"]) if r else None

    def find_payment_request_by_idempotency(
        self, tenant_id: str, idempotency_key: str
    ) -> Optional[dict[str, Any]]:
        r = self._one(
            "SELECT detail_json FROM payment_requests WHERE tenant_id=? AND idempotency_key=? ORDER BY created_at DESC LIMIT 1",
            (tenant_id, idempotency_key),
        )
        return json.loads(r["detail_json"]) if r else None

    def list_payment_requests(self, tenant_id: str, invoice_ref: Optional[str] = None) -> list[dict[str, Any]]:
        q, args = "SELECT detail_json FROM payment_requests WHERE tenant_id=?", [tenant_id]
        if invoice_ref:
            q += " AND invoice_ref=?"
            args.append(invoice_ref)
        return [json.loads(r["detail_json"]) for r in self._all(q + " ORDER BY created_at DESC", args)]

    def find_payment_requests(
        self, tenant_id: str, supplier_id: str, invoice_ref_norm: str
    ) -> list[dict[str, Any]]:
        """Unified S1/S4 lookup for duplicate & partial payment checks (OBL-AMT / RULE-036)."""
        from app.engines.normalize import norm_code

        key = norm_code(invoice_ref_norm)
        rows = self._all(
            """SELECT detail_json FROM payment_requests
               WHERE tenant_id=? AND supplier_id=? AND invoice_ref_norm=?
               ORDER BY created_at ASC""",
            (tenant_id, supplier_id.strip(), key),
        )
        return [json.loads(r["detail_json"]) for r in rows]

    # -------------------------------------------------- payment history (S1-03)
    def save_payment_history(
        self,
        tenant_id: str,
        supplier_id: str,
        invoice_ref: str,
        currency: str,
        status: str,
        entries: list[dict[str, Any]],
        *,
        source: Optional[str] = None,
        confirmed_by: Optional[str] = None,
        confirmed_at: Optional[str] = None,
    ) -> None:
        curr = currency.strip().upper()
        src = source.strip() if isinstance(source, str) and source.strip() else None
        with self._tx():
            self._pg_invoice_lock(tenant_id, supplier_id, invoice_ref)
            self._x(
                """INSERT INTO payment_history(
                       tenant_id, supplier_id, invoice_ref, currency, status,
                       entries_json, source, confirmed_by, confirmed_at, updated_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(tenant_id, supplier_id, invoice_ref, currency) DO UPDATE SET
                       status=excluded.status,
                       entries_json=excluded.entries_json,
                       source=excluded.source,
                       confirmed_by=excluded.confirmed_by,
                       confirmed_at=excluded.confirmed_at,
                       updated_at=excluded.updated_at""",
                (
                    tenant_id,
                    supplier_id.strip(),
                    invoice_ref.strip(),
                    curr,
                    status,
                    json.dumps(entries, default=str),
                    src,
                    confirmed_by,
                    confirmed_at,
                    now(),
                ),
            )

    def confirm_payment_history_none_atomic(
        self,
        tenant_id: str,
        supplier_id: str,
        invoice_ref: str,
        currency: str,
        *,
        source: Optional[str] = None,
        confirmed_by: Optional[str] = None,
        confirmed_at: Optional[str] = None,
        only_if_unknown: bool = False,
    ) -> bool:
        """Atomically record CONFIRMED_NONE without ever overwriting RECORDED history (S1-F03).

        Acquires the per-(tenant, supplier, normalized invoice) advisory lock on PG
        (and BEGIN IMMEDIATE on SQLite) and checks both exact and normalized invoice
        references. When ``only_if_unknown=True`` (used by the API confirm-none action),
        any existing non-UNKNOWN row (RECORDED or CONFIRMED_NONE) is refused.
        """
        from app.engines.normalize import norm_code

        sup = supplier_id.strip()
        ref = invoice_ref.strip()
        curr = currency.strip().upper()
        src = source.strip() if isinstance(source, str) and source.strip() else None
        target_norm = norm_code(ref)

        def _blocks(st: str) -> bool:
            return st != "UNKNOWN" if only_if_unknown else st == "RECORDED"

        with self._tx():
            self._pg_invoice_lock(tenant_id, sup, ref)
            exact = self._one(
                """SELECT status FROM payment_history
                   WHERE tenant_id=? AND supplier_id=? AND invoice_ref=? AND currency=?""",
                (tenant_id, sup, ref, curr),
            )
            if exact is not None and _blocks(exact["status"]):
                return False
            if target_norm:
                candidates = self._all(
                    """SELECT invoice_ref, status FROM payment_history
                       WHERE tenant_id=? AND supplier_id=? AND currency=?""",
                    (tenant_id, sup, curr),
                )
                matched = [c for c in candidates if norm_code(c["invoice_ref"]) == target_norm]
                if any(_blocks(c["status"]) for c in matched) or len(matched) > 1:
                    return False
            self._x(
                """INSERT INTO payment_history(
                       tenant_id, supplier_id, invoice_ref, currency, status,
                       entries_json, source, confirmed_by, confirmed_at, updated_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(tenant_id, supplier_id, invoice_ref, currency) DO UPDATE SET
                       status=excluded.status,
                       entries_json=excluded.entries_json,
                       source=excluded.source,
                       confirmed_by=excluded.confirmed_by,
                       confirmed_at=excluded.confirmed_at,
                       updated_at=excluded.updated_at""",
                (
                    tenant_id,
                    sup,
                    ref,
                    curr,
                    "CONFIRMED_NONE",
                    json.dumps([]),
                    src,
                    confirmed_by,
                    confirmed_at,
                    now(),
                ),
            )
            return True

    def get_payment_history_record(
        self, tenant_id: str, supplier_id: str, invoice_ref: str, currency: str
    ) -> Optional[dict[str, Any]]:
        from app.engines.normalize import norm_code

        sup = supplier_id.strip()
        ref = invoice_ref.strip()
        curr = currency.strip().upper()
        r = self._one(
            """SELECT * FROM payment_history
               WHERE tenant_id=? AND supplier_id=? AND invoice_ref=? AND currency=?""",
            (tenant_id, sup, ref, curr),
        )
        if r is None:
            target_norm = norm_code(ref)
            if target_norm:
                candidates = self._all(
                    """SELECT * FROM payment_history
                       WHERE tenant_id=? AND supplier_id=? AND currency=?""",
                    (tenant_id, sup, curr),
                )
                matched = [c for c in candidates if norm_code(c["invoice_ref"]) == target_norm]
                if len(matched) == 1:
                    r = matched[0]
                elif len(matched) > 1:
                    logger.warning(
                        "Ambiguous normalized payment_history collision for tenant=%s supplier=%s norm=%s currency=%s (%d rows); failing closed to UNKNOWN",
                        tenant_id, sup, target_norm, curr, len(matched),
                    )
                    return None
        if not r:
            return None
        r["entries"] = json.loads(r.pop("entries_json") or "[]")
        return r
