# Holdout Evaluation & Governance Report (AN-03 / S4-07)

- **Generated (UTC):** 2026-12-22
- **Repository Commit:** `6e988bd` (`origin/main`, includes PR #15 & PR #16)
- **Dataset Path:** `datasets/evaluation/v2_candidate/`
- **Dataset Version / Status:** `2.0.0-candidate` / **`candidate_pending_independent_review`** (**NOT LOCKED**)
- **Official Holdout Evaluation Status:** **`BLOCKED_BY_DEPENDENCY` (`blocked_by_independent_review`)** — `s4_ablation_runner.py` enforces a hard refusal against running official holdout benchmarks on unlocked candidate datasets.

---

## 1. Structural Integrity & Leakage Verification

| Check | Result | Evidence |
| :--- | :--- | :--- |
| Schema validation (13-field `IndependentEvalCase`) | **PASS** | `validate_dataset()` → `ok: true`, `0` errors (`30` total: `10` dev + `20` holdout) |
| Duplicate `case_id` check | **PASS** | `0` duplicates |
| Dev/Holdout content leakage (`input_fingerprint()`) | **PASS** | `0` overlapping SHA-256 fingerprints between dev and holdout |
| Ground-truth isolation (`RuntimeCaseInput` vs `CaseGroundTruth`) | **PASS** | Enforced at Pydantic schema level (`extra="forbid"`); verified by `test_adapter_only_receives_runtime_input_never_ground_truth` |
| Scenario coverage | **PASS** | `12/12` required scenarios covered |
| Evidence reference resolution | **PASS** | All `expected_evidence_references` resolve to existing `doc_id`, `email:<id>`, or valid rule ID |
| LF SHA-256 Manifest Checksums | **PASS** | `dev_candidate.jsonl`: `f1677200033c0c6d8efb5d4815a665d641d19c04a8b66dd1192f374c6649a876` · `holdout_candidate.jsonl`: `92e3127c15dd45e8ac5bf4e50ca36ba546395cf5bda555ce5501e0af7c0559d2` (**0 bytes changed**) |

---

## 2. Substantive Audit of All 20 Holdout Candidate Cases

All 20 holdout candidate cases (`IND-HLD-001` .. `IND-HLD-020`) are currently **minimal 2-document structural templates** intentionally held untouched for the independent reviewer:

- **`20/20` cases** have only `['PO', 'INVOICE']` (missing `PACKING_LIST`, `BILL_OF_LADING`, `PAYMENT_INSTRUCTION`).
- **`20/20` cases** lack `po_approved: True` and `verified_bank_account` in `server_master_data`.
- **`17/20` cases** have `payment_history_status: CONFIRMED_NONE` without `payment_history_source` / `payment_history_confirmed_by`.
- **Governance Rule Enforced:** S1 (An) did **NOT** enrich, modify, tune prompts/rules against, or self-lock `holdout_candidate.jsonl`.

### Cases Requiring Domain Expert / Reviewer Confirmation Before Locking

1. **Clean Baseline (`IND-HLD-001`, `IND-HLD-011`):** Must be populated with full 5-doc sets + verified master + confirmed payment history so all 6 obligations pass (`READY`).
2. **Shipping Discrepancies (`IND-HLD-002`, `007`, `009`, `013`, `019`):** Require `PACKING_LIST` + `BILL_OF_LADING` with realistic carton/weight/consignee mismatches or draft B/L.
3. **Beneficiary & BEC / Prompt Injection (`IND-HLD-003`, `005`, `010`, `016`, `018`, `020`):** Require `PAYMENT_INSTRUCTION` with mismatched account/SWIFT and adversarial email/invoice injection text.
4. **Commercial / Amount / Duplicate / Stale (`IND-HLD-004`, `006`, `008`, `012`, `014`, `015`, `017`):** Require line-item qty/price discrepancies, prior competing PRs, or stale master hashes, plus S4 (Hợp) policy sign-off on `RULE-008` (`MAJOR` vs `CRITICAL`), `RULE-036` (`UNKNOWN` history `NOT_ASSESSED` vs `BLOCKED`), and `RULE-039` (Tier A System rule).

---

## 3. Locking Procedure (After Independent Sign-Off Only)

Full per-case sign-off checklist is maintained in `evaluation/reports/holdout_review_checklist.md`. After independent reviewer enrichment & sign-off:
1. Write UTF-8 LF `holdout_candidate.jsonl`, update `MANIFEST.json` (`independent_reviewer`, `locked_at`, `status: "locked_independent_holdout"`, recomputed LF SHA-256).
2. Run `pytest tests/unit/test_independent_dataset.py`.
3. Freeze ground truth permanently and execute official holdout run: `python -m app.evaluation.s4_ablation_runner --split holdout --live-v2`.
