"""REL-A6 — Output directory & live-overwrite guard for evaluation runners.

Prevents s1_doc_eval.py and s4_ablation_runner.py from accidentally overwriting
tracked reports under evaluation/reports/ on default runs, blocks symlink/resolve
bypasses into evaluation/reports/ unless --publish is passed, and refuses to
overwrite an existing live_llm report with mocked/offline output.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Optional

from app.core.paths import REPO_ROOT

CANONICAL_REPORTS_DIR = REPO_ROOT / "evaluation" / "reports"


def _is_within_canonical_reports(path: Path) -> bool:
    canonical = CANONICAL_REPORTS_DIR.resolve()
    resolved = path.resolve()
    return resolved == canonical or canonical in resolved.parents


def resolve_eval_output_dir(
    out_dir: Optional[Path],
    *,
    publish: bool = False,
    run_prefix: str = "eval_run",
) -> Path:
    """Resolve safe output directory for an evaluation run.

    - Default (out_dir=None, publish=False): isolated temp directory outside tracked reports.
    - publish=True and out_dir=None: canonical evaluation/reports/.
    - Explicit out_dir resolving inside evaluation/reports/ requires publish=True (protects symlinks).
    """
    if out_dir is None:
        if publish:
            CANONICAL_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
            return CANONICAL_REPORTS_DIR
        return Path(tempfile.mkdtemp(prefix=f"tg_{run_prefix}_"))

    candidate = Path(out_dir)
    if _is_within_canonical_reports(candidate) and not publish:
        raise ValueError(
            f"Refusing to write inside tracked {CANONICAL_REPORTS_DIR} without explicit --publish "
            f"(resolved target: {candidate.resolve()})"
        )
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def _payload_is_live(data: object) -> bool:
    if not isinstance(data, dict):
        return False
    if data.get("provider_mode") == "live":
        return True
    reports = data.get("reports")
    if isinstance(reports, list):
        return any(isinstance(r, dict) and r.get("execution_mode") == "live_llm" for r in reports)
    return False


def guard_no_mock_overwrite_live(target_json: Path, *, new_is_live: bool) -> None:
    """Refuse to overwrite an existing live LLM report with mocked/offline results."""
    if new_is_live or not target_json.exists():
        return
    try:
        existing = json.loads(target_json.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return
    if _payload_is_live(existing):
        raise ValueError(
            f"Refusing to overwrite existing live LLM report '{target_json}' with mocked/offline output."
        )
