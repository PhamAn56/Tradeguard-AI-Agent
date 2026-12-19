# S1 / S4 Frozen Data Contract Handoff (An -> Hợp)

- **Effective Date:** 2026-12-19
- **Baseline Branch:** `feature/s1` (synced with `origin/main` `1a01049`)
- **Ownership Boundary:**
  - **S1 (An) owns:** Canonical `PaymentRequest`, `PaymentHistorySnapshot`, `PaymentHistoryEntry`, `ServerContextMetadata` (`app/schemas/v2_contracts.py`), and single `RunStore` persistence (`app/repositories/store.py`).
  - **S4-Rules (Hợp) owns:** Engine views/adapters, `amount_check.py` (`OBL-AMT` / `RULE-036`), Obligation Ledger (`app/policies/ledger.py`), and Deterministic Policy Gate (`app/policies/gate.py`).
  - **Non-duplication rule:** S4 MUST NOT create a second `payment_requests` table or redefine domain `PaymentRequest` in `app/schemas/transaction.py`. Post-S4 merge, `ObligationId` / `ObligationStatus` will be re-exported from S4's canonical catalog/ledger (using compatible aliases if needed).

---

## 1. Canonical Schemas (`app/schemas/v2_contracts.py`)

### `PaymentRequest`
- `id: str` (tenant-scoped PR ID, e.g. `PR-XXXXXXXXXXXX`)
- `tenant_id: str`
- `supplier_id: str`
- `invoice_ref: str` (normalized via `app.engines.normalize.norm_code()` in `RunStore` as `invoice_ref_norm`)
- `amount: Decimal` (exact `Decimal`, serialized as string; currency normalized uppercase by S1, **never** FX-converted by S1)
- `currency: str` (uppercase ISO code, e.g. `"USD"`)
- `due_basis: str` (e.g. `"deposit"`, `"balance"`, `"against_copy_bl"`)
- `beneficiary_ref: Optional[str]` (server-resolved reference, never client-supplied)
- `transaction_id: Optional[str]`
- `idempotency_key: Optional[str]` (DB-enforced unique per `(tenant_id, idempotency_key)` where non-null)
- `linked_run_ids: list[str]`
- `documents_hash / master_hash / policy_hash / history_hash: Optional[str]`
- `created_by: str`, `created_at: datetime`, `updated_at: datetime`

### `PaymentHistorySnapshot`
- `tenant_id: str`, `supplier_id: str`, `invoice_ref: str`, `currency: str`
- `status: PaymentHistoryStatus` (`"UNKNOWN" | "CONFIRMED_NONE" | "RECORDED"`)
- `entries: list[PaymentHistoryEntry]` (`entry_id`, `supplier_id`, `invoice_ref`, `amount: Decimal`, `currency`, `kind`, `source`, `confirmed_by`, `confirmed_at`)
- `source: Optional[str] = None` *(server provenance; `None` on legacy rows without provenance -> S4 MUST treat as missing provenance and abstain)*
- `confirmed_by: Optional[str] = None`
- `confirmed_at: Optional[datetime] = None`
- `trust_level: TrustLevel = TrustLevel.TRUSTED`
- Helpers: `.total_paid_amount` (`None` if `UNKNOWN`, `Decimal("0")` if `CONFIRMED_NONE`, exact sum if `RECORDED`); `.has_valid_provenance` (`bool(source and confirmed_by)`).

---

## 2. Frozen `RunStore` Persistence Signatures (`app/repositories/store.py`)

```python
save_payment_request(self, pr: dict[str, Any]) -> None
get_payment_request(self, tenant_id: str, pr_id: str) -> Optional[dict[str, Any]]
find_payment_requests(self, tenant_id: str, supplier_id: str, invoice_ref_norm: str) -> list[dict[str, Any]]
get_payment_history_record(self, tenant_id: str, supplier_id: str, invoice_ref: str, currency: str) -> Optional[dict[str, Any]]
save_payment_history(
    self,
    tenant_id: str,
    supplier_id: str,
    invoice_ref: str,
    currency: str,
    status: str,
    entries: list[dict[str, Any]],
    *,
    source: Optional[str] = None,
    confirmed_by: Optional[str] = None,
    confirmed_at: Optional[str] = None,
) -> None
```

---

## 3. Payload Examples (`UNKNOWN`, `CONFIRMED_NONE`, `RECORDED`)

### A. `UNKNOWN` (missing history — NEVER interpret as `0`)
```json
{
  "tenant_id": "t-harbourline",
  "supplier_id": "SUP-VN-ANPHU",
  "invoice_ref": "INV-APG/26/11",
  "currency": "USD",
  "status": "UNKNOWN",
  "entries": [],
  "source": null,
  "confirmed_by": null,
  "confirmed_at": null,
  "trust_level": "trusted"
}
```

### B. `CONFIRMED_NONE` (requires valid `source` + `confirmed_by` for S4 pass)
```json
{
  "tenant_id": "t-harbourline",
  "supplier_id": "SUP-VN-ANPHU",
  "invoice_ref": "INV-APG/26/11",
  "currency": "USD",
  "status": "CONFIRMED_NONE",
  "entries": [],
  "source": "erp_ap_ledger_export",
  "confirmed_by": "controller@harbourline.hk",
  "confirmed_at": "2026-12-19T10:00:00+00:00",
  "trust_level": "trusted"
}
```

### C. `RECORDED` (exact `Decimal` strings + provenance)
```json
{
  "tenant_id": "t-harbourline",
  "supplier_id": "SUP-VN-ANPHU",
  "invoice_ref": "INV-APG/26/11",
  "currency": "USD",
  "status": "RECORDED",
  "entries": [
    {
      "entry_id": "PAY-DEP-01",
      "supplier_id": "SUP-VN-ANPHU",
      "invoice_ref": "INV-APG/26/11",
      "amount": "2500.125",
      "currency": "USD",
      "kind": "deposit",
      "source": "hsbc_statement_csv",
      "confirmed_by": "treasury@harbourline.hk",
      "confirmed_at": "2026-12-19T10:05:00+00:00"
    }
  ],
  "source": "hsbc_statement_csv",
  "confirmed_by": "treasury@harbourline.hk",
  "confirmed_at": "2026-12-19T10:05:00+00:00",
  "trust_level": "trusted"
}
```

---

## 4. Normalized Invoice Lookup Example & Expected S4 Adapter Behavior

```python
# Both "INV-APG/26/11" and "INVAPG2611" normalize to "INVAPG2611" via norm_code().
# Legacy rows created before invoice_ref_norm existed are automatically backfilled on RunStore startup.
prs = store.find_payment_requests("t-harbourline", "SUP-VN-ANPHU", "INV-APG/26/11")
# Returns all tenant+supplier PRs matching INVAPG2611 across all transactions (ordered created_at ASC).
```

**Expected S4 Adapter Behavior (`amount_check.py` / `OBL-AMT` / `RULE-036`):**
1. **UNKNOWN or missing provenance (`source is None` or `confirmed_by is None`):** `ABSTAIN` (never treat as `0` paid, never pass `OBL-AMT`).
2. **Currency mismatch:** Flag mismatch in S4 — never perform automatic FX conversion.
3. **Adjustments (credit/debit notes):** Unsupported in MVP — `ABSTAIN` in S4 (never guess sign).
4. **Idempotent retry vs business duplicate:** Same `(tenant_id, idempotency_key)` is deduplicated by `PaymentRequestService.create()`; distinct PRs on the same normalized invoice across transactions (`TX-A`, `TX-B`) are both returned by `store.find_payment_requests()` for S4 `RULE-036` duplicate/overpayment evaluation.
