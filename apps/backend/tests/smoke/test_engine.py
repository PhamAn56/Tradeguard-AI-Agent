"""F01: E2E with real tools, persisted state, trace, retry/timeout, allowlist, rerun, supersede."""

import json
import time
from pathlib import Path

import pytest

import make_fixtures
from app.agents.orchestrator.graph import Engine, default_registry
from app.repositories.store import RunStore
from app.agents.tools.registry import Tool, ToolNotAllowed, ToolTimeout, TransientToolError

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


def load(name):
    return json.loads((FIX / name).read_text())


@pytest.fixture
def engine():
    return Engine(store=RunStore(), registry=default_registry(backoff_s=0))


@pytest.mark.parametrize("case,expected", [
    ("case1_clean.json", "ready_for_approval"),
    ("case2_mismatch.json", "blocked"),
    ("case3_beneficiary_change.json", "blocked"),
])
def test_three_demo_cases_e2e(engine, case, expected):
    st = engine.run(load(case))
    assert st["status"] == "awaiting_review"
    assert st["completed_nodes"] == ["ingest", "build_context", "run_checks", "aggregate", "review_gate"]
    assert st["decision"]["status"] == expected
    assert st["approval"]["allowed"] is (expected != "blocked")
    tools = {s["tool"] for s in engine.trace(st["run_id"]) if s["tool"]}
    assert tools == {"ingest", "build_context", "document_check", "shipment_check", "payment_check", "aggregate"}


def test_state_is_persisted_and_reloadable(engine):
    st = engine.run(load("case2_mismatch.json"))
    again = engine.store.load(st["run_id"], st["tenant_id"])
    assert again["decision"] == st["decision"]
    assert engine.store.load(st["run_id"], "other-tenant") is None  # tenant-scoped reads


def test_identical_rerun_is_deduplicated(engine):
    a = engine.run(load("case1_clean.json"))
    b = engine.run(load("case1_clean.json"))
    assert b["run_id"] == a["run_id"] and b.get("deduplicated")
    c = engine.run(load("case1_clean.json"), force=True)
    assert c["run_id"] != a["run_id"] and c["decision"] == a["decision"]


def test_revision_supersedes_previous_run(engine):
    first = engine.run(load("case2_mismatch.json"))
    second = engine.run(load("case2_mismatch_revised.json"))
    assert second["supersedes"] == first["run_id"]
    assert second["changed_docs"] == ["doc-bl-2611", "doc-inv-2611"]
    assert second["decision"]["status"] == "ready_for_approval"
    assert engine.store.load(first["run_id"], first["tenant_id"])["status"] == "superseded"
    assert second["approval"]["valid_for_context_hash"] != first["approval"]["valid_for_context_hash"]


def test_cross_tenant_document_rejected(engine):
    p = load("case1_clean.json")
    p["bill_of_lading"]["tenant_id"] = "t-other"
    st = engine.run(p)
    assert st["status"] == "rejected" and "decision" not in st


def test_invalid_payload_fails_cleanly(engine):
    p = load("case1_clean.json")
    p["po"]["lines"][0]["qty"] = {"value": "two thousand"}
    st = engine.run(p)
    assert st["status"] == "failed" and st["errors"][0]["node"] == "ingest"


def test_transient_error_is_retried(engine):
    calls = {"n": 0}
    real = engine.registry._tools["payment_check"].fn

    def flaky(ctx):
        calls["n"] += 1
        if calls["n"] < 3:
            raise TransientToolError("bank master API 503")
        return real(ctx)

    engine.registry.register(Tool("payment_check", flaky, retries=2))
    st = engine.run(load("case1_clean.json"))
    assert st["decision"]["status"] == "ready_for_approval" and calls["n"] == 3
    attempts = [s for s in engine.trace(st["run_id"]) if s["tool"] == "payment_check"]
    assert [s["ok"] for s in attempts] == [0, 0, 1]


def test_failed_check_tool_blocks_never_ready(engine):
    def boom(ctx):
        raise RuntimeError("parser crashed")

    engine.registry.register(Tool("shipment_check", boom))
    st = engine.run(load("case1_clean.json"))
    assert st["decision"]["status"] == "blocked"
    sys = [f for f in st["decision"]["findings"] if f["rule_id"] == "SYS-001"]
    assert sys and sys[0]["subject"] == "shipment_check"


def test_timeout(engine):
    def slow(ctx):
        time.sleep(1.0)
        return []

    engine.registry.register(Tool("document_check", slow, timeout_s=0.05, retries=1))
    st = engine.run(load("case1_clean.json"))
    assert st["decision"]["status"] == "blocked"
    assert "ToolTimeout" in st["errors"][0]["error"]


def test_allowlist_enforced():
    reg = default_registry(backoff_s=0)
    reg.register(Tool("send_email", lambda *a: None))  # registered but not allowlisted
    with pytest.raises(ToolNotAllowed):
        reg.call("send_email", "x")
    with pytest.raises(ToolNotAllowed):
        reg.call("transfer_money", 1)


def test_crash_then_resume_from_last_node(engine):
    real = engine.registry._tools["aggregate"]

    def crash(*a):
        raise RuntimeError("worker killed")

    engine.registry.register(Tool("aggregate", crash, retries=0))
    st = engine.run(load("case2_mismatch.json"))
    assert st["status"] == "failed"
    assert st["completed_nodes"] == ["ingest", "build_context", "run_checks"]

    engine.registry.register(real)
    resumed = engine.resume(st["run_id"], st["tenant_id"])
    assert resumed["status"] == "awaiting_review" and resumed["decision"]["status"] == "blocked"
    check_calls = [s for s in engine.trace(st["run_id"]) if s["tool"] == "document_check"]
    assert len(check_calls) == 1  # checks were not re-run on resume


def test_sqlite_file_persistence(tmp_path):
    db = str(tmp_path / "runs.sqlite")
    st = Engine(store=RunStore(db), registry=default_registry(0)).run(load("case3_beneficiary_change.json"))
    other_process = Engine(store=RunStore(db))
    assert other_process.store.load(st["run_id"], st["tenant_id"])["decision"]["status"] == "blocked"
    assert len(other_process.trace(st["run_id"])) >= 11


def test_fixture_files_match_generator():
    for name, fn in make_fixtures.CASES.items():
        assert load(name) == json.loads(json.dumps(make_fixtures._fix_versions(fn())))
