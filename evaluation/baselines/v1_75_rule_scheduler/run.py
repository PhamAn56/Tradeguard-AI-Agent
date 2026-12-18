"""V1.75 baseline run (S3-08): rule scheduler on the same tools as the V2 agent.

    cd apps/backend && python ../../evaluation/baselines/v1_75_rule_scheduler/run.py --split dev [--out report.json]

For every case that is not READY it records which skills were loaded, the stop
reason, the tasks/drafts produced and that the gate never became READY. The
ablation against V2 (S4-08) uses the same output shape.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3] / "apps" / "backend"
sys.path.insert(0, str(BACKEND))

from app.agents.orchestrator.graph import Engine  # noqa: E402
from app.agents.runtime.service import evaluate  # noqa: E402
from app.core.paths import EVAL_DATA_DIR  # noqa: E402
from app.evaluation.benchmark import load_split  # noqa: E402
from app.repositories.store import RunStore  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "holdout"], default="dev")
    ap.add_argument("--data", default=str(EVAL_DATA_DIR))
    ap.add_argument("--variant", choices=["v1_75", "v2"], default="v1_75")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    store = RunStore()
    engine = Engine(store=store)
    rows = []
    for case in load_split(Path(a.data), a.split):
        payload = case.get("context") or case.get("payload") or case
        st = engine.run(payload)
        r = evaluate(st, store, variant=a.variant, save=False)
        rows.append({"case_id": case.get("case_id"), "scenario": case.get("scenario"), "gate": r["gate_before"],
                     "ran": r["ran"], "variant": r.get("variant"), "skills": r.get("skills"),
                     "stop_reason": r.get("stop_reason"), "tasks": len(r.get("tasks") or []),
                     "drafts": len(r.get("drafts") or []), "facts": len(r.get("facts") or []),
                     "gate_after": r["gate_after"], "steps": (r.get("budget") or {}).get("steps")})
    ran = [x for x in rows if x["ran"]]
    summary = {"split": a.split, "cases": len(rows), "agent_started": len(ran),
               "stop_reasons": Counter(x["stop_reason"] for x in ran),
               "ready_after_agent": sum(x["gate_after"] == "READY" for x in ran),
               "cases_without_task": sum(x["tasks"] == 0 for x in ran)}
    print(json.dumps(summary, indent=2, default=dict))
    if a.out:
        Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, default=dict))
    return 0 if summary["ready_after_agent"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
