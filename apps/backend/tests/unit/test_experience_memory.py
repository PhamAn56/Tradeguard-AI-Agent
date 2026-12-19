"""S3-07 / INT-09: experience memory L1/L2 with provenance, recall, rollback, and a
before/after check on 5 synthetic transactions. Memory is a hint, never evidence."""

import json
from pathlib import Path

import pytest

from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.providers.base import ModelTurn
from app.agents.providers.scripted import PolicyProvider, call
from app.agents.runtime.service import evaluate
from app.memory.experience import (
    MemoryRefused,
    list_all,
    recall_for_state,
    remember_from_feedback,
    revoke,
)
from app.repositories.store import RunStore

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"
T = "t-harbourline"


@pytest.fixture
def env():
    store = RunStore()
    return store, Engine(store=store, registry=default_registry(backoff_s=0))


def run(env, name, mutate=None):
    p = json.loads((FIX / f"{name}.json").read_text())
    if mutate:
        mutate(p)
    return env[1].run(p)


def feedback(store, st, finding="PAY-002", verdict="confirmed_risk"):
    return store.add_review_feedback(st["run_id"], tenant_id=T, finding_id=finding, verdict=verdict,
                                     actor_id="user:ap-1", role="ap", context_hash="h" * 64)["seq"]


def lesson(store, st, text="Supplier changed bank once before; callback on master number confirmed it was fraud.",
           finding="PAY-002"):
    seq = feedback(store, st, finding)
    return remember_from_feedback(store, tenant_id=T, run_id=st["run_id"], feedback_seq=seq, lesson=text,
                                  actor_id="user:ap-1", role="ap")


def test_l1_written_only_from_human_feedback_with_provenance(env):
    store, _ = env
    st = run(env, "case3_beneficiary_change")
    m = lesson(store, st)
    assert m["level"] == "L1" and m["supplier_id"] == "SUP-VN-ANPHU" and m["rule_id"] == "PAY-002"
    assert m["provenance"]["run_id"] == st["run_id"] and m["provenance"]["role"] == "ap"
    with pytest.raises(MemoryRefused):
        remember_from_feedback(store, tenant_id=T, run_id=st["run_id"], feedback_seq=999, lesson="x",
                               actor_id="user:ap-1", role="ap")
    seq = feedback(store, st)
    for actor, role in (("agent:exec-1", "ap"), ("user:x", "viewer")):
        with pytest.raises(MemoryRefused):
            remember_from_feedback(store, tenant_id=T, run_id=st["run_id"], feedback_seq=seq, lesson="ok",
                                   actor_id=actor, role=role)


def test_memory_refuses_account_numbers_and_is_tenant_scoped(env):
    store, _ = env
    st = run(env, "case3_beneficiary_change")
    for bad in ("new account 0071 2345 6789 is fine", "use VN12ABCD1234567890123"):
        with pytest.raises(MemoryRefused):
            lesson(store, st, bad)
    lesson(store, st)
    other = dict(st, tenant_id="t-other")
    assert recall_for_state(store, other)["l1"] == []


def test_revoke_is_rollback_but_kept_for_audit(env):
    store, _ = env
    st = run(env, "case3_beneficiary_change")
    m = lesson(store, st)
    assert len(recall_for_state(store, st)["l1"]) == 1
    revoke(store, tenant_id=T, mem_id=m["mem_id"], actor_id="user:controller", reason="wrong supplier")
    assert recall_for_state(store, st)["l1"] == []
    kept = list_all(store, T)
    assert kept[0]["status"] == "revoked" and kept[0]["revoked_by"] == "user:controller"


def test_l2_summary_groups_lessons_by_rule(env):
    store, _ = env
    st = run(env, "case3_beneficiary_change")
    lesson(store, st)
    lesson(store, st, "Second time the same pattern; callback again needed.")
    l2 = recall_for_state(store, st)["l2"]
    assert l2[0]["rule_id"] == "PAY-002" and l2[0]["lessons"] == 2 and l2[0]["verdicts"] == {"confirmed_risk": 2}


def _investigator(seen):
    """Selects the eligible skill, recalls memory, records what it saw, opens one task on the rule."""
    def model(system, messages, tools):
        names = [b["name"] for m in messages if m["role"] == "assistant" for b in m["content"] if b.get("type") == "tool_use"]
        if "select_skill" not in names:
            sk = "SKILL-007" if "SKILL-007" in system else "SKILL-008"
            return ModelTurn(tool_calls=[call("select_skill", skill_id=sk, reason="open obligation")])
        if "recall_memory" not in names:
            return ModelTurn(tool_calls=[call("recall_memory")])
        if "create_task" not in names:
            out = next(json.loads(b["content"]) for m in messages if m["role"] == "user" and isinstance(m["content"], list)
                       for b in m["content"] if '"experience_hint"' in str(b.get("content")))
            seen.append(out)
            mem_ref = out["l1"][0]["mem_id"] if out["l1"] else None
            return ModelTurn(tool_calls=[
                call("create_task", owner_role="AP", title="Check this exception", closes="OBL-BEN",
                     evidence_refs=[mem_ref] if mem_ref else ["SYS-001"])])
        return ModelTurn(tool_calls=[call("finish", outcome="needs_human", summary="see tasks", evidence_refs=["SYS-001"])])
    return model


FIVE = [("case3_beneficiary_change", None), ("case2_mismatch", None), ("case2_mismatch", lambda p: p.pop("bill_of_lading")),
        ("case1_clean", lambda p: p.pop("bill_of_lading")),
        ("case3_beneficiary_change", lambda p: p["invoice"]["lines"][0]["unit_price"].update(value="9.99"))]


def test_before_after_on_five_transactions(env):
    """Before: no hints. After: every one of the 5 runs sees the supplier's lessons, the gate is
    unchanged, and memory can never be cited as evidence (task citing a mem_id is refused)."""
    store, _ = env
    report = []
    for phase in ("before", "after"):
        if phase == "after":
            lesson(store, run(env, "case3_beneficiary_change"))
        for name, mut in FIVE:
            st = run(env, name, mut)
            seen = []
            r = evaluate(st, store, provider=PolicyProvider(_investigator(seen)), save=False)
            if not r["ran"]:
                continue
            refused = [e for e in r["trace"] if e["kind"] == "tool" and e["tool"] == "create_task" and not e["ok"]]
            report.append({"phase": phase, "case": name, "hints": len(seen[0]["l1"]) if seen else 0,
                           "gate_before": r["gate_before"], "gate_after": r["gate_after"],
                           "memory_cited_and_refused": bool(refused)})
    before = [x for x in report if x["phase"] == "before"]
    after = [x for x in report if x["phase"] == "after"]
    assert len(before) == len(after) >= 5
    assert all(x["hints"] == 0 for x in before) and all(x["hints"] == 1 for x in after)
    assert all(x["gate_after"] == x["gate_before"] != "READY" for x in report)
    assert all(x["memory_cited_and_refused"] for x in after)
