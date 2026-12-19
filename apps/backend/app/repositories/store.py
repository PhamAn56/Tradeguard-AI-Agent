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
        r = self._x(sql, args).fetchone()
        return dict(r) if r is not None else None

    def _all(self, sql: str, args: tuple | list = ()) -> list[dict]:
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

    # ------------------------------------------------- payment requests (S1-03 / S4-04 unified)
    def save_payment_request(self, pr: dict[str, Any]) -> None:
        from app.engines.normalize import norm_code

        if self.idempotency_index_error:
            raise RuntimeError(self.idempotency_index_error)

        ts = now()
        inv_norm = pr.get("invoice_ref_norm") or norm_code(pr["invoice_ref"])
        with self._tx():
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
                       updated_at=excluded.updated_at""",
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

    def get_payment_history_record(
        self, tenant_id: str, supplier_id: str, invoice_ref: str, currency: str
    ) -> Optional[dict[str, Any]]:
        r = self._one(
            """SELECT * FROM payment_history
               WHERE tenant_id=? AND supplier_id=? AND invoice_ref=? AND currency=?""",
            (tenant_id, supplier_id.strip(), invoice_ref.strip(), currency.strip().upper()),
        )
        if not r:
            return None
        r["entries"] = json.loads(r.pop("entries_json") or "[]")
        return r
