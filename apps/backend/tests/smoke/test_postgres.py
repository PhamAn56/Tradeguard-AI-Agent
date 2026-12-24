"""C01: the same flows on PostgreSQL. Runs when TG_PG_URL points at a server (skipped otherwise).

    TG_PG_URL=postgresql://tg@localhost:5432/postgres pytest tests/test_postgres.py
"""

import json
import os
import uuid
from pathlib import Path

import pytest

PG = os.environ.get("TG_PG_URL")
pytestmark = pytest.mark.skipif(not PG, reason="set TG_PG_URL to run PostgreSQL tests")
FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


@pytest.fixture
def pg_url():
    import psycopg
    name = "tg_test_" + uuid.uuid4().hex[:8]
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    base = PG.rsplit("/", 1)[0]
    yield f"{base}/{name}"
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def test_engine_on_postgres(pg_url):
    from app.agents.orchestrator.graph import Engine, default_registry
    from app.repositories.store import RunStore
    eng = Engine(store=RunStore(pg_url), registry=default_registry(0))
    a = eng.run(json.loads((FIX / "case2_mismatch.json").read_text()))
    b = eng.run(json.loads((FIX / "case2_mismatch_revised.json").read_text()))
    assert a["decision"]["status"] == "blocked" and b["decision"]["status"] == "ready_for_approval"
    again = Engine(store=RunStore(pg_url))  # new connection = another process
    assert again.store.load(a["run_id"], a["tenant_id"])["status"] == "superseded"
    assert len(again.trace(b["run_id"])) >= 11
    assert eng.run(json.loads((FIX / "case2_mismatch_revised.json").read_text()))["deduplicated"]


def test_api_batch_and_review_on_postgres(pg_url):
    from fastapi.testclient import TestClient
    from app.api.v1.endpoints.web import create_app
    cl = TestClient(create_app(pg_url))
    files = [("files", (p.name, p.read_bytes(), "application/pdf")) for p in sorted((FIX / "pdf" / "case1_clean").glob("*"))]
    job = cl.post("/api/batches", files=files).json()
    assert job["run"]["decision"] == "ready_for_approval"
    rid = job["run_id"]
    sha = next(x for x in cl.get(f"/api/runs/{rid}").json()["docs"] if x["key"] == "invoice")["file"]["sha256"]
    assert cl.get(f"/api/files/{sha}").content[:5] == b"%PDF-"
    assert cl.post(f"/api/runs/{rid}/review", json={"action": "approve", "reviewer": "AP"}).status_code == 200
    assert cl.get(f"/api/runs/{rid}").json()["approval"]["approval_valid"]


def test_concurrent_approval_and_status_cas_on_postgres(pg_url):
    """S2-05 on PostgreSQL: two connections approving one snapshot -> one winner; a status write on a snapshot
    that changed underneath (another connection saved a revision) is refused by the conditional UPDATE."""
    import threading

    from fastapi.testclient import TestClient

    from app.api.v1.endpoints.web import create_app
    from app.repositories.store import RunStore
    from tests.smoke.test_safety_suite_s4_09 import _approve, _v2_run

    a = TestClient(create_app(pg_url))
    run_id, tenant = _v2_run(a)
    b = TestClient(create_app(pg_url))
    gate, codes = threading.Barrier(2), []

    def go(cl, who):
        gate.wait()
        codes.append(_approve(cl, run_id, reviewer=who).status_code)

    ts = [threading.Thread(target=go, args=(a, "fm.one")), threading.Thread(target=go, args=(b, "fm.two"))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes) == [200, 409], codes

    s1, s2 = RunStore(pg_url), RunStore(pg_url)
    st = s1.load(run_id, tenant)
    old = st["context_hash"]
    s2.save({**st, "context_hash": "newer-revision"})
    assert s1.set_status(run_id, "approved", expected_context_hash=old) is False
    assert s1.set_status(run_id, "awaiting_review", expected_context_hash="newer-revision") is True


def test_memory_write_and_first_revoke_wins_across_connections_on_postgres(pg_url):
    """REL-H2: a lesson saved through one API process is visible to, and revocable from, another."""
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints.web import create_app
    from app.domain.trust_boundary import strip_server_fields_for_client
    a, b = TestClient(create_app(pg_url)), TestClient(create_app(pg_url))
    p = strip_server_fields_for_client(json.loads((FIX / "case3_beneficiary_change.json").read_text(encoding="utf-8")))
    rid = a.post("/api/runs/json", json=p).json()["run_id"]
    mem = a.post(f"/api/runs/{rid}/feedback", headers={"X-Role": "ap"}, json={
        "finding_id": "PAY-002", "verdict": "true_positive", "note": "Call back first.", "reviewer": "Linh"}).json()["memory"]
    url, body = f"/api/runs/{rid}/memory/{mem['mem_id']}/revoke", {"reason": "wrong supplier", "reviewer": "Hoa"}
    codes = [cl.post(url, headers={"X-Role": "controller"}, json=body).status_code for cl in (b, a)]
    assert codes == [200, 409]
