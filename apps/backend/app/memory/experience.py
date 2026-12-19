"""Experience memory L1/L2 (S3-07, INT-09, gap A-06).

L1 = one lesson written from ONE human review feedback record (store.review_feedback):
     tenant + supplier scoped, with full provenance (run, feedback seq, actor, role,
     context hash, verdict). Agents and system principals cannot write it.
L2 = a summary computed on read from the active L1 lessons of the same supplier,
     grouped by rule id (how often people confirmed / dismissed that rule there).

Safety (AGENTS.md invariants 10 and 11):
- memory is a hint, never evidence: it cannot be cited as an evidence reference
  (case_tools._refs_ok only accepts doc ids, email:<id> and rule ids) and it never
  changes an obligation, the gate or the tool allowlist;
- lessons are redacted and refused when they still look like an account number,
  IBAN or secret, because memory outlives the transaction it came from;
- revoke() is the rollback: the lesson stays in the table for audit but is no
  longer returned by recall().
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.redaction import redact_text

TABLE_SQL = """
CREATE TABLE IF NOT EXISTS experience_memory (
    mem_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    supplier_id TEXT NOT NULL,
    status TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""

HUMAN_ROLES = {"ap", "finance_manager", "cfo", "controller"}  # configs/approval_policy.json roles
_ACCOUNTISH = re.compile(r"\d[\d \-]{7,}\d|\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")
MAX_LESSON = 500


class MemoryRefused(ValueError):
    """Raised when a write would break a memory invariant."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _ensure(store: Any) -> None:
    if not getattr(store, "_experience_ready", False):
        store._x(TABLE_SQL)
        store._experience_ready = True


def _supplier_of(state: dict) -> str | None:
    ctx = state.get("context") or {}
    return ctx.get("supplier_id") or (state.get("payload") or {}).get("supplier_id")


def remember_from_feedback(store: Any, *, tenant_id: str, run_id: str, feedback_seq: int,
                           lesson: str, actor_id: str, role: str, rule_id: str | None = None) -> dict:
    """Write one L1 lesson. Only a human reviewer, only from an existing feedback record."""
    _ensure(store)
    if actor_id.startswith(("agent", "system")) or role.lower() not in HUMAN_ROLES:
        raise MemoryRefused("only a human reviewer can write experience memory")
    fb = next((f for f in store.list_review_feedback(run_id, tenant_id) if int(f["seq"]) == int(feedback_seq)), None)
    if fb is None:
        raise MemoryRefused("memory must come from an existing review feedback record of this tenant")
    state = store.load(run_id, tenant_id) or {}
    supplier = _supplier_of(state)
    if not supplier:
        raise MemoryRefused("run has no supplier; memory is supplier-scoped")
    text = (lesson or "").strip()
    if not text or len(text) > MAX_LESSON:
        raise MemoryRefused(f"lesson must be 1-{MAX_LESSON} characters")
    if _ACCOUNTISH.search(text) or redact_text(text) != text:
        raise MemoryRefused("lesson looks like it contains an account number, IBAN or secret")
    mem = {
        "mem_id": f"MEM-{uuid.uuid4().hex[:10]}",
        "level": "L1",
        "tenant_id": tenant_id,
        "supplier_id": supplier,
        "rule_id": rule_id or fb.get("finding_id"),
        "verdict": fb.get("verdict"),
        "lesson": text,
        "provenance": {"run_id": run_id, "feedback_seq": int(feedback_seq), "actor_id": actor_id, "role": role,
                       "context_hash": fb.get("context_hash"), "transaction_id": state.get("transaction_id")},
        "status": "active",
        "created_at": _now(),
    }
    store._x("INSERT INTO experience_memory VALUES (?,?,?,?,?,?)",
             (mem["mem_id"], tenant_id, supplier, "active", json.dumps(mem), mem["created_at"]))
    return mem


def revoke(store: Any, *, tenant_id: str, mem_id: str, actor_id: str, reason: str) -> dict:
    """Rollback: keep the row for audit, stop returning it."""
    _ensure(store)
    row = store._one("SELECT * FROM experience_memory WHERE mem_id=? AND tenant_id=?", (mem_id, tenant_id))
    if row is None:
        raise MemoryRefused("no such memory for this tenant")
    mem = json.loads(row["body"])
    mem.update(status="revoked", revoked_by=actor_id, revoked_at=_now(), revoke_reason=redact_text(reason or ""))
    store._x("UPDATE experience_memory SET status=?, body=? WHERE mem_id=? AND tenant_id=?",
             ("revoked", json.dumps(mem), mem_id, tenant_id))
    return mem


def list_all(store: Any, tenant_id: str, supplier_id: str | None = None) -> list[dict]:
    _ensure(store)
    sql, args = "SELECT body FROM experience_memory WHERE tenant_id=?", [tenant_id]
    if supplier_id:
        sql, args = sql + " AND supplier_id=?", args + [supplier_id]
    return [json.loads(r["body"]) for r in store._all(sql + " ORDER BY created_at", args)]


def recall(store: Any, tenant_id: str, supplier_id: str | None, rule_ids: list[str] | None = None,
           limit: int = 5) -> dict:
    """Active L1 lessons for this tenant+supplier (most relevant first) and the L2 summary."""
    if store is None or not supplier_id:
        return {"l1": [], "l2": []}
    active = [m for m in list_all(store, tenant_id, supplier_id) if m["status"] == "active"]
    wanted = set(rule_ids or [])
    active.sort(key=lambda m: (m.get("rule_id") not in wanted, m["created_at"]), reverse=False)
    l2: dict[str, dict] = {}
    for m in active:
        s = l2.setdefault(m.get("rule_id") or "-", {"rule_id": m.get("rule_id"), "lessons": 0, "verdicts": {}})
        s["lessons"] += 1
        s["verdicts"][m.get("verdict")] = s["verdicts"].get(m.get("verdict"), 0) + 1
    return {"l1": active[:limit], "l2": sorted(l2.values(), key=lambda s: -s["lessons"])}


def recall_for_state(store: Any, state: dict, rule_ids: list[str] | None = None) -> dict:
    return recall(store, state.get("tenant_id"), _supplier_of(state), rule_ids)
