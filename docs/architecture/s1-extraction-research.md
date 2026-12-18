# S1-01 Research Note: Hybrid Document Extraction & Verbatim Grounding

- **Scope:** S1 (An) · **Backup/Reviewer:** Hiệp (S2)
- **Date:** 2026-12-18
- **Target:** BRD v1.3 §8.5 (`RULE-039`, `RULE-040`), §18 (`AC-MVP-007`, `AC-MVP-014`), §25.2

---

## 1. Decision Summary

Adopt a **Deterministic-First Hybrid Extraction Pipeline** with **Mandatory Verbatim Grounding**:

```text
Uploaded bytes (untrusted)
  → Magic-byte sniff & size/page/macro checks (extract.py)
  → Hash cache lookup (sha256 + extractor_version)
  → Stage 1: Deterministic PDF text / Excel / OCR parser (extract.py)
  → Stage 2 (conditional): LLM/VLM fallback ONLY if doc_type == OTHER,
      mandatory field missing, or confidence < 0.85
  → Stage 3 (mandatory): Verbatim Grounding Verifier (RULE-039)
      for account_number, swift, amount, currency
  → Output: GroundedField[] (missing = None, ungrounded = ABSTAIN)
```

## 2. Options Compared

| Option | Pros | Cons | Decision |
| :--- | :--- | :--- | :--- |
| **A. Deterministic Parser/OCR only (V1)** | Zero token cost, fast (<1s), 100% on structured PDF/XLSX | Fails on unseen supplier layouts; OCR scan status accuracy only 58% | Keep as **Stage 1** |
| **B. Full VLM for every document** | Handles unseen layouts & scans | High cost (~HK\$3.0/case), high latency, hallucination risk on digits | **Rejected** |
| **C. Hybrid (Parser → conditional LLM/VLM) + Verbatim Grounding** | Low cost (~HK\$0.36/case with hash cache), handles unseen layouts, 0 fabricated PASS via RULE-039 | Requires strict prompt isolation (RULE-040) & grounding normalizer | **Selected (S1-04/05)** |

## 3. Non-Negotiable Safety Rules

1. **`RULE-039` (Verbatim Grounding):** `account_number`, `swift`, `amount`, and `currency` extracted by OCR/LLM must match normalized verbatim text in `source_text` on the exact cited page. If not found → `grounded = False` and `ABSTAIN` (never `PASS`).
2. **`RULE-040` (Anti-Anchoring):** Verified Supplier Master, Approved PO Baseline, and Payment History are **never** injected into extraction prompts.
3. **Email Source Restriction:** Uploaded emails may ground `proposed_facts` for unit price / quantity (Case 2) pending human confirmation, but are **strictly forbidden** as grounding for `account_number` or `swift`.
4. **Missing is `None`:** Missing monetary or quantity values remain `None` (never defaulted to `0`).

## 4. Cost & Risk Controls

- **Hash Cache:** Keyed by `sha256(bytes) + extractor_version` so re-uploads and re-runs do not pay LLM extraction cost twice.
- **Unreadable Scans:** Flag `needs_human_confirmation = True` rather than guessing digits.
- **S3 Dependency:** Stage 2 LLM/VLM fallback will call the shared provider adapter finalized in `S3-01` (deferred to `S1-04` after `S1-01..S1-03` merge).
