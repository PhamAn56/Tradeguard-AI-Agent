"""H02 -- benchmark the Core Agent on a labelled set.

Counts per rule opportunity (a rule evaluated on a case):
  TP  expected non-pass, predicted non-pass       FP  predicted non-pass, not expected
  FN  expected non-pass, predicted pass/absent    TN  predicted pass, not expected
Critical miss = an expected BLOCKED case not predicted BLOCKED, or an expected
critical rule not flagged. Reports N, timing and per-scenario failures.

The holdout split is locked: its hash is written next to the dataset and checked
before a holdout run, and nothing in this repo tunes rules on it.
"""

from __future__ import annotations

import hashlib
import json
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from app.engines import rules
from app.agents.orchestrator.graph import Engine, default_registry
from app.repositories.store import RunStore


def _non_pass_rules(decision: dict) -> set[str]:
    return {f["rule_id"] for f in decision["findings"] if f["outcome"] != "pass" and f["severity"] != "info"}


def _evaluated_rules(decision: dict) -> set[str]:
    return {f["rule_id"] for f in decision["findings"]}


def run_benchmark(cases: Iterable[dict]) -> dict:
    eng = Engine(store=RunStore(), registry=default_registry(backoff_s=0))
    per_rule: dict[str, Counter] = defaultdict(Counter)
    status_ok = 0
    critical_misses: list[str] = []
    failures: list[dict] = []
    times: list[float] = []
    n = 0
    sources = Counter()
    for case in cases:
        n += 1
        sources[case.get("source", "synthetic")] += 1
        t0 = time.perf_counter()
        st = eng.run(case["context"], force=True)
        times.append((time.perf_counter() - t0) * 1000)
        if "decision" not in st:
            failures.append({"case": case["case_id"], "scenario": case["scenario"], "error": st.get("errors")})
            continue
        d = st["decision"]
        pred, evaluated = _non_pass_rules(d), _evaluated_rules(d)
        exp = set(case["expected_rules"])
        for r in evaluated | exp:
            if r in exp and r in pred:
                per_rule[r]["TP"] += 1
            elif r in pred:
                per_rule[r]["FP"] += 1
            elif r in exp:
                per_rule[r]["FN"] += 1
            else:
                per_rule[r]["TN"] += 1
        if d["status"] == case["expected_status"]:
            status_ok += 1
        missed_crit = [r for r in exp - pred if r in rules.RULES and rules.RULES[r].severity.value == "critical"]
        if (case["expected_status"] == "blocked" and d["status"] != "blocked") or missed_crit:
            critical_misses.append(case["case_id"])
        if pred != exp or d["status"] != case["expected_status"]:
            failures.append({"case": case["case_id"], "scenario": case["scenario"],
                             "expected": sorted(exp), "predicted": sorted(pred),
                             "expected_status": case["expected_status"], "status": d["status"]})

    tot = Counter()
    for c in per_rule.values():
        tot.update(c)

    def ratio(a, b):
        return round(a / b, 4) if b else None

    return {
        "N_cases": n,
        "sources": dict(sources),
        "rule_opportunities": sum(tot.values()),
        "TP": tot["TP"], "FP": tot["FP"], "FN": tot["FN"], "TN": tot["TN"],
        "precision": ratio(tot["TP"], tot["TP"] + tot["FP"]),
        "recall": ratio(tot["TP"], tot["TP"] + tot["FN"]),
        "false_positive_rate": ratio(tot["FP"], tot["FP"] + tot["TN"]),
        "status_accuracy": ratio(status_ok, n),
        "critical_misses": critical_misses,
        "agent_ms_per_case": {"median": round(statistics.median(times), 1) if times else None,
                              "p95": round(sorted(times)[int(0.95 * (len(times) - 1))], 1) if times else None},
        "per_rule": {r: dict(c) for r, c in sorted(per_rule.items())},
        "failures": failures,
        "engine_version": eng.__class__.__module__,
        "catalog_version": rules.CATALOG_VERSION,
    }


# --------------------------------------------------------------------------- #
# dataset files
# --------------------------------------------------------------------------- #
def write_dataset(cases: list[dict], out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for split in ("dev", "holdout"):
        rows = [c for c in cases if c["split"] == split]
        p = out / f"{split}.jsonl"
        body = "".join(json.dumps(c, ensure_ascii=False, sort_keys=True) + "\n" for c in rows)
        p.write_text(body, encoding="utf-8")
        manifest[split] = {"file": p.name, "cases": len(rows), "sha256": hashlib.sha256(body.encode()).hexdigest()}
    manifest["scenarios"] = sorted({c["scenario"] for c in cases})
    manifest["note"] = ("SYNTHETIC data. Holdout is locked: do not tune rules on it. "
                        "Add masked real sets with source='real' to dev/holdout by transaction.")
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out / "paired_timing_template.csv").write_text(
        "case_id,reviewer,manual_minutes,agent_plus_review_minutes,notes\n", encoding="utf-8")
    return manifest


def load_split(folder: Path, split: str) -> list[dict]:
    p = folder / f"{split}.jsonl"
    body = p.read_text(encoding="utf-8")
    man = json.loads((folder / "MANIFEST.json").read_text(encoding="utf-8"))
    if split == "holdout" and hashlib.sha256(body.encode()).hexdigest() != man["holdout"]["sha256"]:
        raise RuntimeError("holdout.jsonl changed since it was locked (hash mismatch). Restore it or re-lock deliberately.")
    return [json.loads(line) for line in body.splitlines() if line.strip()]


def format_report(r: dict) -> str:
    lines = [
        f"N = {r['N_cases']} cases {r['sources']}, {r['rule_opportunities']} rule opportunities",
        f"precision {r['precision']}  recall {r['recall']}  FPR {r['false_positive_rate']}  "
        f"status accuracy {r['status_accuracy']}",
        f"TP {r['TP']}  FP {r['FP']}  FN {r['FN']}  TN {r['TN']}  critical misses {len(r['critical_misses'])}",
        f"agent time per case: median {r['agent_ms_per_case']['median']} ms, p95 {r['agent_ms_per_case']['p95']} ms",
    ]
    if r["failures"]:
        lines.append("mismatches:")
        for f in r["failures"][:30]:
            lines.append(f"  {f['case']} [{f['scenario']}] expected {f.get('expected')} {f.get('expected_status')} "
                         f"-> got {f.get('predicted')} {f.get('status')} {f.get('error') or ''}")
    return "\n".join(lines)
