"""REL-A6 — Output directory, symlink guard, and live-overwrite protection tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.evaluation.output_guard import (
    CANONICAL_REPORTS_DIR,
    guard_no_mock_overwrite_live,
    resolve_eval_output_dir,
)
from app.evaluation.s4_ablation_runner import run_dev_smoke


def test_rel_a6_default_writes_outside_canonical_reports_and_does_not_touch_tracked_files():
    before_mtime = (CANONICAL_REPORTS_DIR / "s4_ablation_dev_smoke.json").stat().st_mtime_ns
    summary = run_dev_smoke(split="dev", use_live_v2=False)
    out = Path(summary["output_dir"])
    assert out.exists()
    assert CANONICAL_REPORTS_DIR.resolve() not in (out.resolve(), *out.resolve().parents)
    assert (out / "s4_ablation_dev_smoke.json").exists()
    assert (out / "s4_ablation_dev_smoke.md").exists()
    # Tracked canonical report untouched
    assert (CANONICAL_REPORTS_DIR / "s4_ablation_dev_smoke.json").stat().st_mtime_ns == before_mtime


def test_rel_a6_explicit_out_dir_and_symlink_into_canonical_reports_refused_without_publish(tmp_path):
    # Direct path to canonical reports refused without publish=True
    with pytest.raises(ValueError, match="--publish"):
        resolve_eval_output_dir(CANONICAL_REPORTS_DIR, publish=False)

    # Subdir inside canonical reports refused without publish=True
    with pytest.raises(ValueError, match="--publish"):
        resolve_eval_output_dir(CANONICAL_REPORTS_DIR / "raw", publish=False)

    # Symlink pointing to canonical reports MUST ALSO be refused without publish=True
    link = tmp_path / "sneaky_link"
    link.symlink_to(CANONICAL_REPORTS_DIR)
    with pytest.raises(ValueError, match="--publish"):
        resolve_eval_output_dir(link, publish=False)

    # With publish=True, canonical reports directory is permitted explicitly
    assert resolve_eval_output_dir(None, publish=True) == CANONICAL_REPORTS_DIR
    assert resolve_eval_output_dir(link, publish=True) == link


def test_rel_a6_mock_cannot_overwrite_existing_live_report(tmp_path):
    live_ablation = tmp_path / "s4_ablation_dev_live.json"
    live_ablation.write_text(
        json.dumps({"reports": [{"variant": "V2", "execution_mode": "live_llm"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="live LLM report"):
        guard_no_mock_overwrite_live(live_ablation, new_is_live=False)
    # Live overwriting live is permitted
    guard_no_mock_overwrite_live(live_ablation, new_is_live=True)

    live_doc = tmp_path / "s1_doc_eval_raw.json"
    live_doc.write_text(json.dumps({"provider_mode": "live"}), encoding="utf-8")
    with pytest.raises(ValueError, match="live LLM report"):
        guard_no_mock_overwrite_live(live_doc, new_is_live=False)
