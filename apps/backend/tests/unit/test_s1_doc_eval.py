"""S1-07 Unit Tests: Reproducible Document Intelligence Evaluation Runner."""

from __future__ import annotations

from app.evaluation.s1_doc_eval import run_s1_document_evaluation


def test_s1_document_evaluation_runner_produces_artifacts_and_zero_hallucination_accept(tmp_path):
    res = run_s1_document_evaluation(output_dir=tmp_path)
    assert (tmp_path / "s1_doc_eval_raw.json").exists()
    assert (tmp_path / "s1_doc_eval_summary.csv").exists()
    assert (tmp_path / "s1_document_intelligence_report.md").exists()

    mode_a = res["modes"]["A_deterministic"]
    mode_b_cold = res["modes"]["B_hybrid_cold_cache"]
    mode_b_warm = res["modes"]["B_hybrid_warm_cache"]

    # Hybrid improves field accuracy on unseen-layout PDFs while maintaining 0% hallucination acceptance
    assert mode_b_cold["field_accuracy"] > mode_a["field_accuracy"]
    assert mode_b_cold["hallucination_false_acceptance_rate"] == 0.0
    assert mode_b_warm["cache_hit_rate"] > 0.0
    assert mode_b_warm["tokens_in"] == 0 and mode_b_warm["tokens_out"] == 0
    assert res["clean_env_3x_repeatability"]["identical"] is True
