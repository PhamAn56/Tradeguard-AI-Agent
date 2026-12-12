"""B02/H02: dataset is deterministic, labelled, split by transaction; holdout lock works; dev scores clean."""

import json

import pytest

from app.evaluation.benchmark import load_split, run_benchmark, write_dataset
from app.evaluation.synth import SCENARIOS, build


def test_build_is_deterministic_and_big_enough():
    a, b = build(), build()
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert len(a) >= 30 and len({c["case_id"] for c in a}) == len(a)
    assert {c["scenario"] for c in a} == set(SCENARIOS)
    assert all(c["source"] == "synthetic" for c in a)


def test_every_scenario_in_both_splits():
    cs = build()
    for s in SCENARIOS:
        splits = {c["split"] for c in cs if c["scenario"] == s}
        assert splits == {"dev", "holdout"}, s


def test_dev_split_scores_without_critical_misses():
    rep = run_benchmark([c for c in build() if c["split"] == "dev"])
    assert rep["critical_misses"] == []
    assert rep["recall"] == 1.0 and rep["precision"] == 1.0, rep["failures"]


def test_holdout_lock(tmp_path):
    write_dataset(build(), tmp_path)
    assert load_split(tmp_path, "holdout")
    p = tmp_path / "holdout.jsonl"
    p.write_text(p.read_text() + "\n{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="hash mismatch"):
        load_split(tmp_path, "holdout")
