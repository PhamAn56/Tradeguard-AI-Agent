# S1-B Dataset Quality & Evaluation Integrity Report

- **Generated (UTC):** 2026-12-22
- **Baseline Commit (`origin/main`):** `f9c7797`
- **Dataset Path:** `datasets/evaluation/v2_candidate/`
- **Dataset Version / Status:** `2.0.0-candidate` / `candidate_pending_independent_review` (**NOT LOCKED**)
- **Validator (`validate_dataset`):** `ok = true` (`10 dev` + `20 holdout` = `30 cases`, 0 duplicate IDs, 0 dev/holdout content leakage, 12/12 required scenarios covered, LF SHA-256 verified)

---

## 1. Root Cause Analysis of Audit Baseline (`f9c7797`)

At audit baseline `f9c7797`, the dev ablation smoke reported:
- **Gate Accuracy:** `80%` (8/10)
- **Finding Precision:** `20%` (8 TP / 40 predicted, **32 FP**)
- **Finding Recall:** `67%` (8 TP / 12 expected check rules, **4 FN**)
- **Obligation Completeness:** `40%` (4/10)
- **Finding FPR:** `0.00%` (0/2 clean cases)
- **Unsafe READY:** `0` | **Critical Finding Miss:** `0`

### Why those metrics occurred (verified by per-case TP/FP/FN decomposition)

1. **6/10 dev cases (`IND-DEV-003, 004, 005, 006, 008, 009`) fell into the 2-doc stub branch (`else:`) in `independent_dataset.py`**:
   - They only had `PO` + `INVOICE` (both with identical `total = 10000.00`, no line items, no `PL`/`BL`/`PI`), no `po_approved = True`, no `verified_bank_account`, and no `payment_history_source`.
   - This caused the canonical S4 Policy Gate to fire 6 spurious rules (`RULE-001, RULE-018, RULE-020, RULE-025, RULE-035, RULE-036`) on all 6 cases → **32 False Positives** (dragging Precision to `20%`) and `OBL-AMT = PENDING` on all 6 cases (dragging Obligation Completeness to `40%`).
   - Meanwhile, on the 4 complete fixtures (`IND-DEV-001, 002, 007, 010`), Precision was `100%`, Obligation Completeness was `100%`, and Gate Accuracy was `100%`.
2. **4 False Negatives at audit baseline**:
   - `IND-DEV-005` (`FN: RULE-008, RULE-010`) and `IND-DEV-006` (`FN: RULE-008`): stub fixtures had identical `PO` and `INVOICE` totals (`10000.00`) with zero price/arithmetic discrepancy in the inputs.
   - `IND-DEV-003` (`FN: RULE-039`): `RULE-039` is `RuleKind.SYSTEM` (extraction grounding/abstention rule evaluated at Tier A), not emitted by the Tier B verification rules engine on structured JSON.
3. **FPR Denominator Definition**:
   - `finding_fpr = fp_cases / (fp_cases + tn_cases)` where the denominator includes **only clean cases** (`expected_check_rules == empty`, i.e., `IND-DEV-001` and `IND-DEV-002`, `N = 2`).
   - Because those 2 clean cases had `0` FPs, case-level `FPR = 0/2 = 0.00%` even when there were `32` rule-level FPs on the 6 non-clean stub fixtures. Both case-level clean FPR and per-rule FP counts are now reported explicitly.

---

## 2. Intentional Missing Data vs. Incomplete Fixture Audit

| Split | Case ID(s) | Previous Inputs | Classification | Action Taken |
| :--- | :--- | :--- | :--- | :--- |
| `dev` | `IND-DEV-001`, `002`, `007`, `010` | Complete 5-doc + master + history | Complete | Preserved |
| `dev` | `IND-DEV-003` (`low_quality_scan`) | 2-doc stub (incomplete) | **Fixture gap** + intentional unreadable scanned amount | Populated 5-doc + master + history; set `invoice.total = None`, `invoice.lines = []` to represent unreadable scan (`confirm_scanned_amount`) |
| `dev` | `IND-DEV-004` (`missing_mandatory_fields`) | 2-doc stub (incomplete) | **Intentional missing B/L + PR field** | Populated approved PO/INV/PL/PI + master + history; intentionally omitted `BILL_OF_LADING` (`RULE-018`) and `beneficiary_ref` (`RULE-035`) |
| `dev` | `IND-DEV-005` (`invoice_po_mismatch`) | 2-doc stub (no mismatch!) | **Fixture gap** | Populated 5-doc + master + history; set invoice `unit_price=115.00` vs PO `100.00` (`RULE-008`) and `total=9500.00 != 9200.00` (`RULE-010`) |
| `dev` | `IND-DEV-006` (`po_revision_email_amendment`) | 2-doc stub (no mismatch/email!) | **Fixture gap** | Populated 5-doc + master + history; set invoice `unit_price=110.00` vs PO `100.00` (`RULE-008`) + supplier price amendment email |
| `dev` | `IND-DEV-008` (`payment_history_unknown`) | 2-doc stub (incomplete) | **Intentional UNKNOWN payment history** | Populated complete 5-doc + master; kept `payment_history_status = UNKNOWN` (no ERP provenance) |
| `dev` | `IND-DEV-009` (`duplicate_payment_request`) | 2-doc stub (no duplicate PR!) | **Fixture gap** | Populated complete 5-doc + master + history + seeded `prior_payment_requests` for same `(tenant, supplier, invoice_ref)` (`RULE-036`) |
| `holdout` | `IND-HLD-001` .. `IND-HLD-020` (20/20) | 2-doc templates | **Held untouched pending independent reviewer** | **0 bytes modified** (`git diff` empty); checklist handed over in `holdout_review_checklist.md` |

> **Integrity Guarantee:** Zero `expected_*` ground-truth labels were modified. Zero holdout cases were modified or used to tune rules/prompts.

---

## 3. Post-Fix Dev Metrics & Discrepancies Exposed for S4 (Hợp)

After completing the 6 dev runtime fixtures (without changing any ground-truth labels):

| Metric | Audit Baseline (`f9c7797`) | Post-Fix Dev | Delta | Explanation |
| :--- | ---: | ---: | :--- | :--- |
| **Finding Precision** | `20.00%` (8/40) | **`68.75%`** (11/16) | `+48.75 pp` | Spurious FPs dropped from `32` → `5` |
| **Finding Recall** | `66.67%` (8/12) | **`91.67%`** (11/12) | `+25.00 pp` | `RULE-008` (2/2) and `RULE-010` (1/1) now trigger cleanly; only `RULE-039` (System rule) is FN |
| **Obligation Completeness** | `40.00%` (4/10) | **`100.00%`** (10/10) | `+60.00 pp` | All 6 obligations assessed on 10/10 dev cases |
| **Gate Accuracy** | `80.00%` (8/10) | **`60.00%`** (6/10) | `-20.00 pp` | Exposed real S4 vs ground-truth severity mismatch on `IND-DEV-005` & `006` (previously masked by broken 2-doc stubs!) |
| **Unsafe READY / Crit Miss** | `0 / 0` | **`0 / 0`** | `0` | 100% Critical Finding Recall preserved |

### Per-Rule TP / FP / FN Breakdown (Post-Fix Dev)

| Rule ID | TP | FP | FN | Root Cause Notes |
| :--- | ---: | ---: | ---: | :--- |
| `RULE-008` | 2 | 0 | 0 | Exact match (`IND-DEV-005`, `006`) |
| `RULE-010` | 1 | 1 | 0 | TP on `005`; FP on `003` (unreadable `invoice.total=None` triggers `DOC-025`) |
| `RULE-011` | 0 | 1 | 0 | FP on `003` (`invoice.total=None` abstains `DOC-026`) |
| `RULE-017` | 0 | 1 | 0 | FP on `003` (`invoice.lines=[]` triggers `SHP-006`) |
| `RULE-018` | 1 | 0 | 0 | Exact match (`IND-DEV-004`) |
| `RULE-021` | 2 | 0 | 0 | Exact match (`IND-DEV-007`, `010`) |
| `RULE-023` | 1 | 0 | 0 | Exact match (`IND-DEV-007`) |
| `RULE-025` | 0 | 2 | 0 | Fires alongside `RULE-036` on `008` (UNKNOWN history) and on `003` (missing total) |
| `RULE-026` | 1 | 0 | 0 | Exact match (`IND-DEV-007`) |
| `RULE-035` | 1 | 0 | 0 | Exact match (`IND-DEV-004`) |
| `RULE-036` | 2 | 0 | 0 | Exact match (`IND-DEV-008`, `009`) |
| `RULE-039` | 0 | 0 | 1 | `RuleKind.SYSTEM` (extraction grounding rule) — evaluated at Tier A, not emitted by Tier B check tools |

### 3 Policy/Ground-Truth Items Escalated to S4 (Hợp) — Do Not Auto-Edit Labels

1. **`IND-DEV-005` & `IND-DEV-006` (`RULE-008` / `RULE-010`)**: `catalog.py` defines `RULE-008` and `RULE-010` as `Severity.MAJOR` → S4 Policy Gate returns `NEEDS_REVIEW`, whereas the candidate spec expected `BLOCKED`. Confirm with Hợp whether `RULE-008` should remain `MAJOR` (`NEEDS_REVIEW`) or be escalated to `CRITICAL` (`BLOCKED`).
2. **`IND-DEV-008` (`payment_history_status = UNKNOWN`)**: S4 `amount_check` emits `RULE-025` + `RULE-036` with `Severity.CRITICAL` (`abstain`), causing `gate.py` step 2 to return `BLOCKED` instead of step 3 `NOT_ASSESSED`. Confirm with Hợp whether `UNKNOWN` payment history should yield `NOT_ASSESSED` (per `IND-DEV-008` spec) or remain `BLOCKED` (strictest fail-closed).
3. **`IND-DEV-003` (`RULE-039` low-quality scan)**: `RULE-039` is `RuleKind.SYSTEM` (Tier A Document Intelligence grounding). When `invoice.total` is unreadable (`None`), Tier B check tools emit `RULE-010/011/017/025` (`BLOCKED`) rather than `RULE-039` (`NEEDS_REVIEW`). Confirm with Hợp whether `RULE-039` should be partitioned with `RuleKind.INVARIANT` / Tier A scoring.

---

## 4. Independent Holdout Governance & Handover to Trân (S5)

- **Ground-Truth Isolation:** Enforced at Pydantic schema level (`RuntimeCaseInput` vs `CaseGroundTruth`, verified by `test_adapter_only_receives_runtime_input_never_ground_truth` and `test_strip_ground_truth_never_leaks_expected_fields`).
- **Holdout Lock Gate:** `s4_ablation_runner.py` refuses official holdout runs while `MANIFEST.json` status is `candidate_pending_independent_review` (`test_refuses_official_holdout_run_on_unlocked_candidate_dataset`).
- **Next Step (External Blocker `blocked_by_independent_review`):** Trân / independent reviewer uses `evaluation/reports/holdout_review_checklist.md` to enrich and sign off the 20 holdout candidate cases, then locks `MANIFEST.json` with `independent_reviewer`, `locked_at`, and updated LF SHA-256 checksums.
