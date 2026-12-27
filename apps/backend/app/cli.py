"""Command line: run a case end-to-end and print decision + trace.

    python -m app run ../../datasets/synthetic/case2_mismatch.json [--db runs.sqlite]
    python -m app run ../../datasets/synthetic/case2_mismatch.json ../../datasets/synthetic/case2_mismatch_revised.json
"""

from __future__ import annotations

import argparse
import json
import os

from app.core.paths import EVAL_DATA_DIR
import sys

from app.agents.orchestrator.graph import Engine
from app.repositories.store import RunStore

ICON = {"not_assessed": "NOT ASSESSED", "ready_for_approval": "READY", "needs_review": "REVIEW", "blocked": "BLOCKED"}


def _print(state: dict, engine: Engine, show_trace: bool) -> None:
    print(f"\n=== {state['transaction_id']}  run={state['run_id']}  status={state['status']}"
          + ("  (deduplicated)" if state.get("deduplicated") else ""))
    if state.get("supersedes"):
        print(f"    supersedes {state['supersedes']}; changed docs: {', '.join(state.get('changed_docs', []))}")
    for e in state.get("errors", []):
        print(f"    ERROR at {e['node']}: {e['error']}")
    d = state.get("decision")
    if d:
        print(f"    DECISION: {ICON[d['status']]}  counts={d['counts']}")
        for r in d["reasons"]:
            print(f"      - {r}")
        for f in d["findings"]:
            if f["outcome"] == "pass":
                continue
            ev = ", ".join(f"{x['doc_id']}@v{x['doc_version']}" + (f" p{x['page']}" if x.get("page") else "")
                           for x in f["evidence"][:3])
            print(f"      [{f['outcome'].upper():7}|{f['severity']:8}] {f['rule_id']} {f.get('subject') or ''}: "
                  f"{f['message']}  (expected={f.get('expected')} actual={f.get('actual')})  src: {ev}")
        if d["callback_checklist"]:
            print("    INDEPENDENT VERIFICATION CHECKLIST:")
            for i, s in enumerate(d["callback_checklist"], 1):
                print(f"      {i}. {s['step']}")
    if show_trace:
        print("    trace:")
        for s in engine.trace(state["run_id"]):
            print(f"      {s['seq']:>2} {s['node']:<14} {s['tool'] or '-':<15} ok={bool(s['ok'])} "
                  f"{s['duration_ms'] if s['duration_ms'] is not None else '':>4}ms {s['detail'] or ''}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run one or more case files in order (same DB)")
    r.add_argument("files", nargs="+")
    r.add_argument("--db", default=":memory:")
    r.add_argument("--trace", action="store_true")
    r.add_argument("--json", action="store_true", help="print final state(s) as JSON")
    sv = sub.add_parser("serve", help="start the web app (G01/G02) on http://127.0.0.1:8000")
    sv.add_argument("--db", default=os.environ.get("TG_DB", "tradeguard.sqlite"),
                    help="SQLite path or postgresql:// URL (env TG_DB)")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--seed", action="store_true", help="load the 3 demo cases on start")
    ds = sub.add_parser("dataset", help="B02: build the synthetic labelled dataset")
    ds.add_argument("--out", default=str(EVAL_DATA_DIR))
    ds.add_argument("--per-scenario", type=int, default=3)
    ds.add_argument("--seed", type=int, default=2026)
    bm = sub.add_parser("benchmark", help="H02: score the agent on a labelled split")
    bm.add_argument("--data", default=str(EVAL_DATA_DIR))
    bm.add_argument("--split", choices=["dev", "holdout"], default="dev")
    bm.add_argument("--out", help="write the full JSON report here")
    bm.add_argument("--via", choices=["json", "pdf", "xlsx", "png"], default="json",
                    help="json = context as labelled; pdf/xlsx/png = render, read/OCR, extract, assemble, then check")
    rl = sub.add_parser("rules", help="S4-01: export Rule Catalog v2 (level, closure, obligation) for review")
    rl.add_argument("--format", choices=["md", "csv"], default="md")
    rl.add_argument("--out", help="write to this file instead of stdout")
    ls = sub.add_parser("ledger-sample", help="S4-A: masked Obligation Ledger of a demo case run as a V2 Payment Request")
    ls.add_argument("--case", choices=["case1", "case2", "case3", "case4", "all"], default="all")
    ls.add_argument("--out", help="directory: write <case>.json there instead of printing")
    ag = sub.add_parser("agent", help="S3-03: run a case, then the V2 agent (or V1.75) on it")
    ag.add_argument("file")
    ag.add_argument("--variant", choices=["v2", "v1_75"], default="v2")
    ag.add_argument("--explain", choices=["ap", "cfo"], help="also print the SKILL-011 explanation")
    a = ap.parse_args(argv)

    if a.cmd == "rules":
        from pathlib import Path

        from app.policies.catalog import render
        text = render(a.format)
        if a.out:
            Path(a.out).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        return 0

    if a.cmd == "ledger-sample":
        from pathlib import Path

        from app.policies.ledger_view import ledger_from_state, ledger_sample
        from app.policies.sample_runs import CASES, load_case, v2_run
        from app.schemas.transaction import TransactionContext
        names = list(CASES) if a.case == "all" else [a.case]
        for name in names:
            payload = load_case(name)
            state, store = v2_run(payload)
            raw = state["policy_gate"]
            led = ledger_from_state(state)
            sample = ledger_sample(led, TransactionContext.model_validate(payload), gate=raw["gate"], label=name)
            text = json.dumps(sample, indent=2, ensure_ascii=False) + "\n"
            if a.out:
                out = Path(a.out)
                out.mkdir(parents=True, exist_ok=True)
                (out / f"{name}.json").write_text(text, encoding="utf-8")
            else:
                sys.stdout.write(text)
        return 0

    if a.cmd == "agent":
        from app.agents.runtime.explain import explain
        from app.agents.runtime.service import evaluate
        store = RunStore()
        engine = Engine(store=store)
        with open(a.file, encoding="utf-8") as fh:
            st = engine.run(json.load(fh))
        r = evaluate(st, store, variant=a.variant)
        print(f"=== {st['transaction_id']}  gate={r['gate_before']}")
        if not r["ran"]:
            print("    " + r["reason"])
            return 0
        print(f"    variant={r['variant']} model={r['model']} skills={r['skills']} stop={r['stop_reason']}"
              + (f"  ({r['note']})" if r.get("note") else ""))
        if r["stop_reason"] in ("SYSTEM_FAILURE", "POLICY_DENIED", "BUDGET_EXHAUSTED") and r.get("stop_detail"):
            print(f"    stop detail: {r['stop_detail'][:200]}")
        for ev in r["trace"]:
            if ev["kind"] == "tool":
                print(f"      {ev['step']:>2} {ev['tool']:<20} {'ok ' if ev['ok'] else 'ERR'} {ev['detail'][:110]}")
        for f in r["facts"]:
            print(f"    FACT (pending human) {f['field']} = {f['value']}  from {f['source_ref']}")
        for t in r["tasks"]:
            print(f"    TASK [{t['owner_role']}] {t['title']}" + (f"  call {t['callback_phone']}" if t.get("callback_phone") else ""))
        for d in r["drafts"]:
            print(f"    DRAFT to {d['recipient']}: {d['subject']}")
        if r.get("finish"):
            print(f"    SUMMARY: {r['finish']['summary']}")
        print(f"    gate after agent: {r['gate_after']}  budget={r['budget']['steps']} steps")
        if a.explain:
            for line in explain(st, a.explain)["sentences"]:
                print(f"    > {line}")
        return 0

    if a.cmd == "dataset":
        from pathlib import Path

        from app.evaluation.benchmark import write_dataset
        from app.evaluation.synth import build
        man = write_dataset(build(a.per_scenario, a.seed), Path(a.out))
        print(f"dev {man['dev']['cases']} cases, holdout {man['holdout']['cases']} cases (locked "
              f"{man['holdout']['sha256'][:12]}), {len(man['scenarios'])} scenarios -> {a.out}")
        return 0
    if a.cmd == "benchmark":
        from pathlib import Path

        from app.evaluation.benchmark import format_report, load_split, run_benchmark
        cases = load_split(Path(a.data), a.split)
        if a.via != "json":
            from app.evaluation.via_docs import run_via_documents
            rep = run_via_documents(cases, a.via)
            crit = [m for m in rep["mismatches"] if m["expected_status"] == "blocked" and m["status"] != "blocked"]
            silent = [m for m in rep["mismatches"] if m["expected_status"] != "ready_for_approval"
                      and m["status"] == "ready_for_approval"]
            rep["critical_misses"] = [m["case"] for m in crit]
            rep["silent_misses"] = [m["case"] for m in silent]
            print(f"[{a.split} via {a.via}] N = {rep['N_cases']} cases, field accuracy {rep['field_accuracy']} "
                  f"({rep['fields_correct']}/{rep['fields_checked']}), status accuracy {rep['status_accuracy']}, "
                  f"critical misses {len(crit)}, silent misses {len(silent)}")
            for m in rep["mismatches"][:20]:
                print(f"  {m['case']} [{m['scenario']}] {m['expected_status']} -> {m['status']}  {m['predicted']}")
            if a.out:
                Path(a.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
            return 0 if not crit and not silent else 2
        rep = run_benchmark(cases)
        rep["split"] = a.split
        print(f"[{a.split}] " + format_report(rep))
        if a.out:
            Path(a.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
        return 0 if not rep["critical_misses"] else 2

    if a.cmd == "serve":
        try:
            import uvicorn

            from app.api.v1.endpoints.web import create_app
        except ImportError:
            print('Web extras missing. Run:  pip install -e ".[web]"')
            return 1
        shown = a.db.split("@")[-1] if a.db.startswith("postgres") else a.db  # never print the password
        print(f"TradeGuard UI on http://{a.host}:{a.port}  (db: {shown})")
        uvicorn.run(create_app(a.db, seed=a.seed), host=a.host, port=a.port, log_level="warning")
        return 0

    engine = Engine(store=RunStore(a.db))
    states = []
    for path in a.files:
        with open(path, encoding="utf-8") as fh:
            st = engine.run(json.load(fh))
        states.append(st)
        if not a.json:
            _print(st, engine, a.trace)
    if a.json:
        for st in states:
            st.pop("payload", None)
        json.dump(states, sys.stdout, indent=2, ensure_ascii=False, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
