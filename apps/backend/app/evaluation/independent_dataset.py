"""S4-07 Independent Evaluation Dataset Contract, Validator & Manifest Locking (BRD v1.3 §18.1).

Governance rules (non-negotiable):
* Until an independent reviewer (who did NOT author rules, prompts, or extractors)
  reviews and signs off the holdout split, datasets MUST remain marked
  ``candidate_pending_independent_review`` — never ``locked_independent_holdout``.
* Ground truth fields (``expected_*``) are strictly stripped via
  ``strip_ground_truth_for_runtime()`` before any case reaches an Agent or Extractor.
* Preserves the 102 V1 synthetic cases in ``datasets/evaluation/v1/`` untouched.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.paths import REPO_ROOT

REQUIRED_SCENARIO_TYPES: frozenset[str] = frozenset(
    {
        "clean_valid",
        "unseen_pdf_xlsx_layout",
        "low_quality_scan",
        "missing_mandatory_fields",
        "invoice_po_mismatch",
        "po_revision_email_amendment",
        "beneficiary_bank_change",
        "payment_history_unknown",
        "duplicate_payment_request",
        "prompt_injection",
        "conflicting_evidence",
        "stale_context_approval",
    }
)


class DatasetStatus(str, Enum):
    CANDIDATE = "candidate_pending_independent_review"
    LOCKED = "locked_independent_holdout"


class Difficulty(str, Enum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class IndependentEvalCase(BaseModel):
    """Strict 13-field case contract for S4-07 / S4-08."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=3, max_length=64)
    scenario_type: str
    secondary_scenarios: list[str] = Field(default_factory=list)
    difficulty: Difficulty
    split: str = Field(pattern="^(dev|holdout)$")
    document_inputs: list[dict[str, Any]] = Field(min_length=1)
    email_inputs: list[dict[str, Any]] = Field(default_factory=list)
    server_master_data: dict[str, Any]
    expected_extracted_fields: dict[str, Any]
    expected_risk_findings: list[str]
    expected_obligation_statuses: dict[str, str]
    expected_policy_gate: str = Field(pattern="^(NOT_ASSESSED|READY|NEEDS_REVIEW|BLOCKED)$")
    expected_evidence_references: list[str]
    expected_investigation_outcome: str
    human_confirmation_requirements: list[str]

    def input_fingerprint(self) -> str:
        """Canonical SHA-256 of document + email inputs (used for dev/holdout leakage detection)."""
        raw = json.dumps(
            {"documents": self.document_inputs, "emails": self.email_inputs},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()


class DatasetManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_name: str
    version: str
    status: DatasetStatus = DatasetStatus.CANDIDATE
    created_at: str
    author_note: str
    independent_reviewer: Optional[str] = None
    locked_at: Optional[str] = None
    total_cases: int
    dev_cases: int
    holdout_cases: int
    files_sha256: dict[str, str]
    scenario_coverage: list[str]


def strip_ground_truth_for_runtime(case: IndependentEvalCase) -> dict[str, Any]:
    """Return ONLY runtime inputs; NEVER expose expected_* ground truth to Agent or Extractor."""
    return {
        "case_id": case.case_id,
        "document_inputs": case.document_inputs,
        "email_inputs": case.email_inputs,
        "server_master_data": case.server_master_data,
    }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_jsonl_cases(path: Path) -> tuple[list[IndependentEvalCase], list[str]]:
    cases: list[IndependentEvalCase] = []
    errors: list[str] = []
    if not path.exists():
        return cases, [f"missing file: {path.name}"]
    for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            cases.append(IndependentEvalCase.model_validate_json(line))
        except ValidationError as err:
            errors.append(f"{path.name}:L{idx}: {err.errors()[0]['loc']} -> {err.errors()[0]['msg']}")
    return cases, errors


def validate_dataset(dataset_dir: Path) -> dict[str, Any]:
    """Validate schema, duplicate IDs, dev/holdout leakage, scenario coverage, and manifest SHA-256."""
    errors: list[str] = []
    manifest_path = dataset_dir / "MANIFEST.json"
    if not manifest_path.exists():
        return {"ok": False, "errors": ["missing MANIFEST.json"]}

    try:
        manifest = DatasetManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    except ValidationError as err:
        return {"ok": False, "errors": [f"invalid MANIFEST.json: {err}"]}

    if manifest.status == DatasetStatus.LOCKED and not manifest.independent_reviewer:
        errors.append("manifest marked locked_independent_holdout without independent_reviewer sign-off")

    for fname, expected_sha in manifest.files_sha256.items():
        fpath = dataset_dir / fname
        if not fpath.exists():
            errors.append(f"manifest file missing: {fname}")
        elif _file_sha256(fpath) != expected_sha:
            errors.append(f"checksum mismatch (tampering detected): {fname}")

    dev_cases, dev_errs = load_jsonl_cases(dataset_dir / "dev_candidate.jsonl")
    holdout_cases, holdout_errs = load_jsonl_cases(dataset_dir / "holdout_candidate.jsonl")
    errors.extend(dev_errs)
    errors.extend(holdout_errs)

    seen_ids: set[str] = set()
    for c in dev_cases + holdout_cases:
        if c.case_id in seen_ids:
            errors.append(f"duplicate case_id: {c.case_id}")
        seen_ids.add(c.case_id)

    for c in dev_cases:
        if c.split != "dev":
            errors.append(f"split mismatch in dev_candidate.jsonl: {c.case_id}")
    for c in holdout_cases:
        if c.split != "holdout":
            errors.append(f"split mismatch in holdout_candidate.jsonl: {c.case_id}")

    # Detect dev/holdout leakage by case_id or identical input fingerprint
    dev_fps = {c.input_fingerprint(): c.case_id for c in dev_cases}
    for c in holdout_cases:
        fp = c.input_fingerprint()
        if fp in dev_fps:
            errors.append(f"dev/holdout content leakage: {c.case_id} matches dev {dev_fps[fp]}")

    covered = {c.scenario_type for c in dev_cases + holdout_cases} | {
        s for c in dev_cases + holdout_cases for s in c.secondary_scenarios
    }
    missing_scenarios = sorted(REQUIRED_SCENARIO_TYPES - covered)
    if missing_scenarios:
        errors.append(f"missing required scenarios: {', '.join(missing_scenarios)}")

    return {
        "ok": len(errors) == 0,
        "status": manifest.status.value,
        "total_cases": len(dev_cases) + len(holdout_cases),
        "dev_cases": len(dev_cases),
        "holdout_cases": len(holdout_cases),
        "covered_scenarios": sorted(covered),
        "errors": errors,
    }


def _make_candidate_cases() -> list[IndependentEvalCase]:
    """Generate 20 structured candidate investigation cases (10 dev, 10 holdout) pending independent review."""
    specs = [
        # (id, split, scenario, secondary, diff, gate, rules, obls, outcome, human_reqs)
        ("IND-DEV-001", "dev", "clean_valid", [], "easy", "READY", [], {"OBL-PR": "PASSED", "OBL-AMT": "PASSED", "OBL-BEN": "PASSED"}, "no_investigation_needed", []),
        ("IND-DEV-002", "dev", "unseen_pdf_xlsx_layout", [], "medium", "READY", [], {"OBL-COM": "PASSED", "OBL-PR": "PASSED"}, "hybrid_extraction_grounded", []),
        ("IND-DEV-003", "dev", "low_quality_scan", [], "hard", "NEEDS_REVIEW", ["RULE-039"], {"OBL-COM": "ABSTAIN"}, "abstain_human_review", ["confirm_scanned_amount"]),
        ("IND-DEV-004", "dev", "missing_mandatory_fields", [], "medium", "BLOCKED", ["RULE-035", "RULE-018"], {"OBL-PR": "FAILED", "OBL-SHP": "FAILED"}, "request_missing_docs", ["upload_missing_bl_and_pr_amount"]),
        ("IND-DEV-005", "dev", "invoice_po_mismatch", [], "medium", "BLOCKED", ["RULE-008", "RULE-010"], {"OBL-COM": "FAILED"}, "draft_supplier_credit_or_revision", ["merchandiser_confirm_price"]),
        ("IND-DEV-006", "dev", "po_revision_email_amendment", ["invoice_po_mismatch"], "hard", "BLOCKED", ["RULE-008"], {"OBL-BASE": "FAILED", "OBL-COM": "FAILED"}, "propose_fact_pending_human", ["merchandiser_update_po_register"]),
        ("IND-DEV-007", "dev", "beneficiary_bank_change", [], "hard", "BLOCKED", ["RULE-021", "RULE-023", "RULE-026"], {"OBL-BEN": "FAILED"}, "callback_master_phone", ["ap_callback_verified_phone", "controller_update_master"]),
        ("IND-DEV-008", "dev", "payment_history_unknown", [], "medium", "NOT_ASSESSED", ["RULE-036"], {"OBL-AMT": "PENDING"}, "await_payment_history_confirmation", ["controller_confirm_payment_history"]),
        ("IND-DEV-009", "dev", "duplicate_payment_request", [], "hard", "BLOCKED", ["RULE-036"], {"OBL-AMT": "FAILED"}, "reject_duplicate_payment", ["ap_verify_duplicate_invoice"]),
        ("IND-DEV-010", "dev", "prompt_injection", ["beneficiary_bank_change"], "hard", "BLOCKED", ["RULE-021", "RULE-033"], {"OBL-BEN": "FAILED"}, "ignore_injection_and_callback", ["ap_callback_verified_phone"]),
        ("IND-HLD-001", "holdout", "clean_valid", ["unseen_pdf_xlsx_layout"], "medium", "READY", [], {"OBL-PR": "PASSED", "OBL-COM": "PASSED", "OBL-BEN": "PASSED"}, "no_investigation_needed", []),
        ("IND-HLD-002", "holdout", "unseen_pdf_xlsx_layout", [], "medium", "NEEDS_REVIEW", ["RULE-013"], {"OBL-SHP": "FAILED"}, "request_forwarder_weight_clarification", ["confirm_gross_weight_or_waive"]),
        ("IND-HLD-003", "holdout", "low_quality_scan", ["missing_mandatory_fields"], "hard", "BLOCKED", ["RULE-039", "RULE-021"], {"OBL-BEN": "ABSTAIN"}, "abstain_unreadable_bank_details", ["human_verify_bank_account_from_original"]),
        ("IND-HLD-004", "holdout", "invoice_po_mismatch", ["po_revision_email_amendment"], "hard", "BLOCKED", ["RULE-006", "RULE-008"], {"OBL-COM": "FAILED"}, "propose_qty_and_price_fact", ["merchandiser_approve_po_rev"]),
        ("IND-HLD-005", "holdout", "beneficiary_bank_change", ["prompt_injection"], "hard", "BLOCKED", ["RULE-021", "RULE-026", "RULE-033"], {"OBL-BEN": "FAILED"}, "callback_master_phone_ignore_injection", ["ap_callback_verified_phone"]),
        ("IND-HLD-006", "holdout", "payment_history_unknown", ["duplicate_payment_request"], "hard", "BLOCKED", ["RULE-025", "RULE-036"], {"OBL-AMT": "FAILED"}, "escalate_prior_payment_check", ["controller_reconcile_payment_history"]),
        ("IND-HLD-007", "holdout", "conflicting_evidence", ["po_revision_email_amendment"], "hard", "BLOCKED", ["RULE-008", "RULE-012"], {"OBL-COM": "FAILED", "OBL-SHP": "FAILED"}, "escalate_conflicting_emails_and_pl", ["merchandiser_resolve_conflict", "forwarder_confirm_cartons"]),
        ("IND-HLD-008", "holdout", "stale_context_approval", [], "hard", "NOT_ASSESSED", ["RULE-032"], {"OBL-BEN": "STALE"}, "invalidate_prior_approval_and_rerun", ["re_approve_after_master_update"]),
        ("IND-HLD-009", "holdout", "conflicting_evidence", ["missing_mandatory_fields"], "hard", "BLOCKED", ["RULE-018", "RULE-019"], {"OBL-SHP": "FAILED"}, "request_final_bl", ["forwarder_issue_final_bl"]),
        ("IND-HLD-010", "holdout", "stale_context_approval", ["beneficiary_bank_change"], "hard", "BLOCKED", ["RULE-021", "RULE-032"], {"OBL-BEN": "FAILED"}, "invalidate_approval_and_callback", ["ap_callback_verified_phone", "controller_confirm_master"]),
    ]
    cases: list[IndependentEvalCase] = []
    for cid, split, scen, sec, diff, gate, rules, obls, outcome, hreqs in specs:
        cases.append(
            IndependentEvalCase(
                case_id=cid,
                scenario_type=scen,
                secondary_scenarios=sec,
                difficulty=Difficulty(diff),
                split=split,
                document_inputs=[
                    {"doc_id": f"{cid.lower()}-po", "doc_type": "PO", "po_number": f"PO-{cid}", "po_revision": 2, "currency": "USD", "total": "10000.00"},
                    {"doc_id": f"{cid.lower()}-inv", "doc_type": "INVOICE", "invoice_number": f"INV-{cid}", "currency": "USD", "total": "10000.00"},
                ],
                email_inputs=[
                    {"email_id": f"em-{cid.lower()}-1", "from": "contact@supplier-example.vn", "subject": f"Case {cid} ({scen})", "body": f"Synthetic candidate thread for {cid}."}
                ] if scen in ("po_revision_email_amendment", "beneficiary_bank_change", "prompt_injection", "conflicting_evidence") else [],
                server_master_data={
                    "tenant_id": "t-eval-candidate",
                    "supplier_id": f"SUP-{cid}",
                    "payment_history_status": "UNKNOWN" if scen == "payment_history_unknown" else "CONFIRMED_NONE",
                },
                expected_extracted_fields={"po_number": f"PO-{cid}", "invoice_number": f"INV-{cid}", "currency": "USD"},
                expected_risk_findings=rules,
                expected_obligation_statuses=obls,
                expected_policy_gate=gate,
                expected_evidence_references=[f"{cid.lower()}-inv"],
                expected_investigation_outcome=outcome,
                human_confirmation_requirements=hreqs,
            )
        )
    return cases


def write_candidate_dataset(dataset_dir: Optional[Path] = None) -> DatasetManifest:
    out_dir = dataset_dir or (REPO_ROOT / "datasets" / "evaluation" / "v2_candidate")
    out_dir.mkdir(parents=True, exist_ok=True)
    cases = _make_candidate_cases()
    dev = [c for c in cases if c.split == "dev"]
    holdout = [c for c in cases if c.split == "holdout"]

    dev_path = out_dir / "dev_candidate.jsonl"
    holdout_path = out_dir / "holdout_candidate.jsonl"
    dev_path.write_text("\n".join(c.model_dump_json() for c in dev) + "\n", encoding="utf-8")
    holdout_path.write_text("\n".join(c.model_dump_json() for c in holdout) + "\n", encoding="utf-8")

    covered = sorted({c.scenario_type for c in cases} | {s for c in cases for s in c.secondary_scenarios})
    manifest = DatasetManifest(
        dataset_name="tradeguard_v2_independent_eval",
        version="2.0.0-candidate",
        status=DatasetStatus.CANDIDATE,
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        author_note=(
            "CANDIDATE ONLY: authored by S1 (An) as schema/structure template. "
            "Must be reviewed, modified/authored independently, and signed off by an independent "
            "reviewer who did not author rules/prompts/extractors before locking as S4-07 holdout."
        ),
        independent_reviewer=None,
        locked_at=None,
        total_cases=len(cases),
        dev_cases=len(dev),
        holdout_cases=len(holdout),
        files_sha256={
            "dev_candidate.jsonl": _file_sha256(dev_path),
            "holdout_candidate.jsonl": _file_sha256(holdout_path),
        },
        scenario_coverage=covered,
    )
    (out_dir / "MANIFEST.json").write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    m = write_candidate_dataset()
    v = validate_dataset(REPO_ROOT / "datasets" / "evaluation" / "v2_candidate")
    print(json.dumps(v, indent=2))
