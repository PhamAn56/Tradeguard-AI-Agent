"""S1 -> S4 adapter (app.policies.payment_context), against the frozen contract in
docs/architecture/s1-s4-contract-handoff.md.

Covers the mapping UNKNOWN / CONFIRMED_NONE / RECORDED, provenance that is carried over and never
invented, adjustments that abstain, tenant isolation, and the end-to-end BUG-02 / BUG-06 behaviour
through the S1 RunStore and the PolicyGateRunner.
"""

import copy
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from conftest import build, pr_lookup, seed_pr
from app.engines.payment_risk.amount_check import amount_check, history_problem
from app.policies.payment_context import (
    PaymentContextError, StorePaymentLookups, history_view, request_view, with_payment_context,
)
from app.policies.runner import PolicyGateRunner
from app.repositories.store import RunStore
from app.schemas.transaction import Outcome, PaidKind, PaymentRequestView
from app.schemas.v2_contracts import (
    PaymentHistoryEntry, PaymentHistorySnapshot, PaymentHistoryStatus, PaymentRequest, TrustLevel,
)

T = "t-harbourline"
SUP, INV, CUR = "SUP-VN-ANPHU", "INV-APG-2611", "USD"
AT = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)


def canon_pr(**over) -> PaymentRequest:
    d = dict(id="PR-001", tenant_id=T, supplier_id=SUP, invoice_ref=INV, amount=Decimal("13195.00"), currency=CUR,
             due_basis="against_copy_bl", beneficiary_ref="master:t-harbourline:SUP-VN-ANPHU", created_by="server",
             created_at=AT, updated_at=AT, transaction_id="TX-1")
    d.update(over)
    return PaymentRequest(**d)


def entry(**over) -> PaymentHistoryEntry:
    d = dict(entry_id="PAY-1", supplier_id=SUP, invoice_ref=INV, amount=Decimal("100.10"), currency=CUR, kind="payment",
             source="hsbc_statement_csv", confirmed_by="treasury@harbourline.hk", confirmed_at=AT)
    d.update(over)
    return PaymentHistoryEntry(**d)


def snap(status=PaymentHistoryStatus.CONFIRMED_NONE, entries=(), **over) -> PaymentHistorySnapshot:
    d = dict(tenant_id=T, supplier_id=SUP, invoice_ref=INV, currency=CUR, status=status, entries=list(entries),
             source="erp_ap_ledger_export", confirmed_by="controller@harbourline.hk", confirmed_at=AT)
    d.update(over)
    return PaymentHistorySnapshot(**d)


# ---- request view ----------------------------------------------------------------------------- #
def test_request_view_copies_values_without_defaults():
    v = request_view(canon_pr())
    assert isinstance(v, PaymentRequestView)
    assert (v.id, v.supplier_id, v.invoice_ref, v.currency, v.due_basis, v.created_by) == (
        "PR-001", SUP, INV, CUR, "against_copy_bl", "server")
    assert v.amount == Decimal("13195.00") and v.beneficiary_ref == "master:t-harbourline:SUP-VN-ANPHU"


def test_request_view_accepts_the_stored_dict_and_rejects_garbage():
    assert request_view(canon_pr().model_dump(mode="json")).id == "PR-001"
    with pytest.raises(PaymentContextError):
        request_view({"id": "PR-X"})  # not a canonical request: never half-trusted


# ---- history mapping -------------------------------------------------------------------------- #
def test_unknown_history_is_none_never_zero():
    assert history_view(snap(PaymentHistoryStatus.UNKNOWN, source=None, confirmed_by=None, confirmed_at=None)) is None
    assert history_view(None) is None


def test_confirmed_none_keeps_provenance_and_confirmation():
    v = history_view(snap())
    assert v.confirmed_none_paid is True and v.paid_items == []
    assert (v.source, v.confirmed_by, v.confirmed_at) == ("erp_ap_ledger_export", "controller@harbourline.hk", AT)
    assert v.invoice_ref == INV


def test_recorded_maps_entries_exactly():
    v = history_view(snap(PaymentHistoryStatus.RECORDED,
                          [entry(entry_id="DEP-1", kind="deposit", amount=Decimal("2500.125")), entry()]))
    assert v.confirmed_none_paid is False
    assert [(i.kind, i.amount, i.currency, i.reference) for i in v.paid_items] == [
        (PaidKind.DEPOSIT, Decimal("2500.125"), CUR, "DEP-1"), (PaidKind.PAYMENT, Decimal("100.10"), CUR, "PAY-1")]
    assert v.source == "erp_ap_ledger_export" and v.confirmed_by == "controller@harbourline.hk"


@pytest.mark.parametrize("kind", ["adjustment", "credit_note", "refund", ""])
def test_unsupported_entry_kinds_are_marked_not_guessed(kind):
    v = history_view(snap(PaymentHistoryStatus.RECORDED, [entry(kind=kind)]))
    assert v.paid_items[0].kind == PaidKind.UNSUPPORTED


def test_untrusted_snapshot_is_not_used():
    assert history_view(snap(trust_level=TrustLevel.UNTRUSTED)) is None


# ---- provenance is never invented (legacy rows) ---------------------------------------------- #
def ctx_with(raw, hist):
    d = copy.deepcopy(raw)
    d["payment_request"] = request_view(canon_pr()).model_dump(mode="json")
    d["payment_history"] = hist.model_dump(mode="json") if hist is not None else None
    d["other_payment_requests"] = []
    return build({k: v for k, v in d.items() if v is not None})


def test_legacy_snapshot_without_source_abstains(raw):
    ctx = ctx_with(raw, history_view(snap(source=None)))
    assert ctx.payment_history.source is None
    assert history_problem(ctx).reason == "unconfirmed_history"


def test_legacy_snapshot_without_confirmer_abstains(raw):
    ctx = ctx_with(raw, history_view(snap(confirmed_by=None)))
    assert history_problem(ctx).reason == "unconfirmed_history"


def test_blank_source_is_missing_not_accepted(raw):
    assert history_view(snap(source="   ")).source is None


def test_one_entry_without_provenance_taints_the_record(raw):
    v = history_view(snap(PaymentHistoryStatus.RECORDED, [entry(), entry(entry_id="PAY-2", source=" ")]))
    assert v.source is None


def test_adjustment_makes_the_engine_abstain(raw):
    ctx = ctx_with(raw, history_view(snap(PaymentHistoryStatus.RECORDED, [entry(kind="adjustment")])))
    assert history_problem(ctx).reason == "unsupported_history_kind"
    assert any(f.outcome == Outcome.ABSTAIN for f in amount_check(ctx))


def test_recorded_without_entries_is_incomplete(raw):
    ctx = ctx_with(raw, history_view(snap(PaymentHistoryStatus.RECORDED, [])))
    assert history_problem(ctx).reason == "incomplete_history"


def test_full_provenance_passes_the_history_check(raw):
    ctx = ctx_with(raw, history_view(snap()))
    assert history_problem(ctx) is None


# ---- store lookups: tenant isolation, normalisation, history ----------------------------------- #
def view(**over) -> PaymentRequestView:
    return request_view(canon_pr(**over))


def test_lookup_is_normalised_cross_transaction_and_tenant_scoped():
    s = RunStore()
    seed_pr(s, T, view(id="PR-1", invoice_ref="INV-APG/26/11"), transaction_id="TX-1")
    seed_pr(s, T, view(id="PR-2", invoice_ref="inv apg 26 11"), transaction_id="TX-2")
    seed_pr(s, "other-tenant", view(id="PR-3"), transaction_id="TX-3")
    got = StorePaymentLookups(s).payment_requests(T, SUP, "INVAPG2611")
    assert sorted(p.id for p in got) == ["PR-1", "PR-2"]
    assert StorePaymentLookups(s).payment_requests("other-tenant", SUP, "INVAPG2611")[0].id == "PR-3"


def test_lookup_rejects_a_record_of_another_tenant():
    class Leaky:
        def find_payment_requests(self, *a):
            return [canon_pr(tenant_id="someone-else").model_dump(mode="json")]

        def get_payment_history_record(self, *a):
            return None

    with pytest.raises(PaymentContextError):
        StorePaymentLookups(Leaky()).payment_requests(T, SUP, "INVAPG2611")


def test_history_lookup_missing_record_is_none():
    assert StorePaymentLookups(RunStore()).payment_history(T, SUP, INV, CUR) is None


def test_history_lookup_reads_what_s1_saved_including_source():
    s = RunStore()
    s.save_payment_history(T, SUP, INV, CUR, "CONFIRMED_NONE", [], source="erp_ap_ledger_export",
                           confirmed_by="controller@harbourline.hk", confirmed_at=AT.isoformat())
    v = StorePaymentLookups(s).payment_history(T, SUP, INV, CUR)
    assert v.confirmed_none_paid and v.source == "erp_ap_ledger_export"


def test_history_lookup_legacy_row_without_source_abstains(raw):
    s = RunStore()
    s.save_payment_history(T, SUP, INV, CUR, "CONFIRMED_NONE", [], confirmed_by="controller@harbourline.hk",
                           confirmed_at=AT.isoformat())  # no source: a pre-migration row
    v = StorePaymentLookups(s).payment_history(T, SUP, INV, CUR)
    assert v.source is None
    assert history_problem(ctx_with(raw, v)).reason == "unconfirmed_history"


# ---- with_payment_context --------------------------------------------------------------------- #
def test_with_payment_context_replaces_client_values(raw):
    d = copy.deepcopy(raw)
    d["payment_request"] = {"id": "FORGED", "supplier_id": SUP, "amount": "1"}
    d["payment_history"] = {"invoice_ref": INV, "confirmed_none_paid": True, "source": "x", "confirmed_by": "y"}
    ctx = build(d)
    out = with_payment_context(ctx, canon_pr(), StorePaymentLookups(RunStore()))
    assert out.payment_request.id == "PR-001"
    assert out.payment_history is None  # nothing stored: unknown, not whatever the payload said


def test_with_payment_context_without_request_clears_both(raw):
    d = copy.deepcopy(raw)
    d["payment_request"] = {"id": "FORGED"}
    out = with_payment_context(build(d), None, StorePaymentLookups(RunStore()))
    assert out.payment_request is None and out.payment_history is None


def test_with_payment_context_refuses_another_tenants_request(raw):
    with pytest.raises(PaymentContextError):
        with_payment_context(build(raw), canon_pr(tenant_id="someone-else"), StorePaymentLookups(RunStore()))


# ---- end to end through S1 store, adapter and Policy Gate -------------------------------------- #
def seeded_store(history=True):
    s = RunStore()
    if history:
        s.save_payment_history(T, SUP, INV, CUR, "CONFIRMED_NONE", [], source="erp_ap_ledger_export",
                               confirmed_by="controller@harbourline.hk", confirmed_at=AT.isoformat())
    return s


def verify(raw, store, pr=None, tx="TX-2026-0001"):
    lookups = StorePaymentLookups(store)
    ctx = with_payment_context(build({**copy.deepcopy(raw), "transaction_id": tx}), pr or canon_pr(), lookups)
    return PolicyGateRunner(payment_requests=lookups.payment_requests).verify(ctx.model_dump(mode="json"))


def test_e2e_confirmed_none_with_source_reaches_ready(raw):
    res = verify(raw, seeded_store())
    assert res["readiness"] == "READY", res["raw_result"]["gate"]


def test_e2e_unknown_history_is_never_ready(raw):
    res = verify(raw, seeded_store(history=False))
    assert res["readiness"] != "READY"
    assert any(f["reason_code"] == "missing_payment_history" for f in res["findings"])


def test_e2e_legacy_history_without_source_is_never_ready(raw):
    s = RunStore()
    s.save_payment_history(T, SUP, INV, CUR, "CONFIRMED_NONE", [], confirmed_by="controller@harbourline.hk",
                           confirmed_at=AT.isoformat())
    res = verify(raw, s)
    assert res["readiness"] != "READY"
    assert any(f["reason_code"] == "unconfirmed_history" for f in res["findings"])


def test_e2e_bug06_same_invoice_other_transaction_is_a_duplicate(raw):
    s = seeded_store()
    seed_pr(s, T, view(id="PR-OLD"), transaction_id="TX-OLD")
    res = verify(raw, s, pr=canon_pr(id="PR-NEW", invoice_ref="inv apg 2611"))
    assert res["readiness"] == "BLOCKED"
    assert any(f["rule_id"] == "RULE-036" and f["reason_code"] == "duplicate_invoice" for f in res["findings"])


def test_e2e_other_tenants_request_is_not_a_duplicate(raw):
    s = seeded_store()
    seed_pr(s, "other-tenant", view(id="PR-OLD"), transaction_id="TX-OLD")
    assert verify(raw, s)["readiness"] == "READY"


def test_e2e_a_request_is_not_its_own_duplicate(raw):
    s = seeded_store()
    seed_pr(s, T, view(), transaction_id="TX-1")
    assert verify(raw, s)["readiness"] == "READY"
