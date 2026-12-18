"""S4-07 Unit Tests: Independent Dataset Contract, Leakage/Tampering Validation & Ablation Interface."""

from __future__ import annotations

import json

import pytest

from app.core.paths import REPO_ROOT
from app.evaluation.ablation_interface import BenchmarkVariant, ExecutionMode, VariantCaseResult
from app.evaluation.independent_dataset import (
    CaseGroundTruth,
    DatasetStatus,
    REQUIRED_SCENARIO_TYPES,
    RuntimeCaseInput,
    load_jsonl_cases,
    render_case_documents,
    strip_ground_truth_for_runtime,
    validate_dataset,
    write_candidate_dataset,
)


def test_v2_candidate_dataset_validates_and_is_not_prematurely_locked():
    d = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    res = validate_dataset(d)
    assert res["ok"] is True, res["errors"]
    assert res["status"] == DatasetStatus.CANDIDATE.value
    assert res["total_cases"] >= 30
    assert res["dev_cases"] >= 10 and res["holdout_cases"] >= 20
    assert REQUIRED_SCENARIO_TYPES <= set(res["covered_scenarios"])

    # V1 102-case baseline remains untouched (68 dev + 34 holdout)
    v1_manifest = json.loads((REPO_ROOT / "datasets" / "evaluation" / "v1" / "MANIFEST.json").read_text(encoding="utf-8"))
    assert v1_manifest["dev"]["cases"] + v1_manifest["holdout"]["cases"] == 102


def test_strip_ground_truth_never_leaks_expected_fields():
    d = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    cases, errs = load_jsonl_cases(d / "holdout_candidate.jsonl")
    assert not errs and cases
    runtime_obj = cases[0].to_runtime_input()
    gt_obj = cases[0].to_ground_truth()
    assert isinstance(runtime_obj, RuntimeCaseInput)
    assert isinstance(gt_obj, CaseGroundTruth)
    runtime = strip_ground_truth_for_runtime(cases[0])
    assert set(runtime.keys()) == {"case_id", "document_inputs", "email_inputs", "server_master_data"}
    assert not any(k.startswith("expected_") for k in runtime)
    assert not hasattr(runtime_obj, "expected_policy_gate")
    assert not hasattr(runtime_obj, "expected_risk_findings")


def test_render_case_documents_produces_valid_pdf_and_xlsx():
    d = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    cases, errs = load_jsonl_cases(d / "dev_candidate.jsonl")
    assert not errs and cases
    runtime_obj = cases[0].to_runtime_input()

    pdfs = render_case_documents(runtime_obj, fmt="pdf")
    assert len(pdfs) == len(runtime_obj.document_inputs)
    for fname, raw in pdfs:
        assert fname.endswith(".pdf")
        assert raw.startswith(b"%PDF")

    xlsxs = render_case_documents(runtime_obj, fmt="xlsx")
    assert len(xlsxs) == len(runtime_obj.document_inputs)
    for fname, raw in xlsxs:
        assert fname.endswith(".xlsx")
        assert raw.startswith(b"PK")


def test_validator_detects_unresolved_evidence_reference(tmp_path):
    write_candidate_dataset(tmp_path)
    hpath = tmp_path / "holdout_candidate.jsonl"
    lines = hpath.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row["expected_evidence_references"].append("nonexistent-doc-999")
    lines[0] = json.dumps(row)
    hpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
    res = validate_dataset(tmp_path)
    assert res["ok"] is False
    assert any("unresolved expected_evidence_reference" in e for e in res["errors"])


def test_validator_detects_duplicate_id_leakage_and_tampering(tmp_path):
    write_candidate_dataset(tmp_path)
    assert validate_dataset(tmp_path)["ok"] is True

    # 1. Tamper holdout without updating MANIFEST -> checksum mismatch detected
    hpath = tmp_path / "holdout_candidate.jsonl"
    orig = hpath.read_text(encoding="utf-8")
    hpath.write_text(orig + "\n", encoding="utf-8")
    res_tamper = validate_dataset(tmp_path)
    assert res_tamper["ok"] is False
    assert any("checksum mismatch" in e for e in res_tamper["errors"])

    # 2. Inject dev case into holdout -> duplicate ID + content leakage detected
    dev_first = (tmp_path / "dev_candidate.jsonl").read_text(encoding="utf-8").splitlines()[0]
    leaked = json.loads(dev_first)
    leaked["split"] = "holdout"
    hpath.write_text(orig + json.dumps(leaked) + "\n", encoding="utf-8")
    res_leak = validate_dataset(tmp_path)
    assert res_leak["ok"] is False
    assert any("duplicate case_id" in e for e in res_leak["errors"])
    assert any("content leakage" in e for e in res_leak["errors"])


def test_ablation_interface_forbids_misrepresenting_v175_as_live_llm():
    with pytest.raises(ValueError, match="cannot be labelled as live_llm"):
        VariantCaseResult(
            case_id="IND-HLD-001",
            variant=BenchmarkVariant.V1_75,
            execution_mode=ExecutionMode.LIVE_LLM,
            predicted_gate="READY",
            expected_gate="READY",
            gate_correct=True,
        )


def test_dataset_generation_and_checksums_use_consistent_lf_across_platforms(tmp_path):
    """Regression test: JSONL and MANIFEST.json must use LF line endings on all OSes."""
    import hashlib

    manifest = write_candidate_dataset(tmp_path)
    repo_dir = REPO_ROOT / "datasets" / "evaluation" / "v2_candidate"
    repo_manifest = json.loads((repo_dir / "MANIFEST.json").read_text(encoding="utf-8"))

    for base_dir in (tmp_path, repo_dir):
        for fname in ("dev_candidate.jsonl", "holdout_candidate.jsonl", "MANIFEST.json"):
            raw = (base_dir / fname).read_bytes()
            assert b"\r\n" not in raw, f"{base_dir / fname} contains CRLF line endings"
            assert b"\r" not in raw, f"{base_dir / fname} contains CR bytes"

    # Freshly generated LF checksums must match the committed repository MANIFEST checksums
    for fname in ("dev_candidate.jsonl", "holdout_candidate.jsonl"):
        expected_lf_sha = hashlib.sha256((tmp_path / fname).read_bytes()).hexdigest()
        assert manifest.files_sha256[fname] == expected_lf_sha
        assert repo_manifest["files_sha256"][fname] == expected_lf_sha
        assert hashlib.sha256((repo_dir / fname).read_bytes()).hexdigest() == expected_lf_sha
