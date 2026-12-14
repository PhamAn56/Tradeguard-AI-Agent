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
