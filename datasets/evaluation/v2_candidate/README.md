# TradeGuard V2 Independent Evaluation Dataset (`v2_candidate`)

- **Status:** `candidate_pending_independent_review` *(NOT locked — do not report as locked independent holdout until signed off)*
- **Baseline Preserved:** `datasets/evaluation/v1/` (102 synthetic cases) remains completely untouched.
- **Total Candidate Cases:** 30 (`10 dev` + `20 holdout`) covering all 12 required investigation scenarios (including combined multi-issue cases). Meets the ≥20 holdout candidate case target while remaining unlocked for independent reviewer authoring/sign-off.

## Independent Locking Protocol (BRD v1.3 §18.1)

1. An independent reviewer (who did **not** write financial rules, Agent prompts, or extractors) reviews, modifies, or replaces the `holdout_candidate.jsonl` cases and ground truth.
2. Recompute SHA-256 checksums in `MANIFEST.json`, populate `independent_reviewer` and `locked_at`, and change `status` to `locked_independent_holdout`.
3. Run `python -m app.evaluation.independent_dataset` (or `pytest tests/unit/test_independent_dataset.py`) to verify zero missing fields, zero duplicate IDs, zero dev/holdout content leakage, and valid SHA-256 checksums.
4. Never edit ground truth after locking, and never expose `expected_*` fields to the Agent or Extractor (`strip_ground_truth_for_runtime()`).
