"""E02 DoD: wrong package count, missing documents, fields that don't correspond."""

from conftest import build, by_rule, not_pass
from app.engines.verification.shipment_check import shipment_check
from app.schemas.transaction import Outcome, Severity


def test_clean(raw):
    assert not_pass(shipment_check(build(raw))) == []


def test_package_count_mismatch(raw):
    raw["bill_of_lading"]["packages"]["value"] = 118
    f = by_rule(shipment_check(build(raw)), "SHP-001")[0]
    assert f.outcome == Outcome.FAIL and f.expected == "120" and f.actual == "118"
    assert {e.doc_id for e in f.evidence} == {"doc-pl-2611", "doc-bl-2611"}


def test_gross_weight_tolerance(raw):
    raw["bill_of_lading"]["gross_weight_kg"]["value"] = "2015.0"  # +0.25% within 0.5%
    assert by_rule(shipment_check(build(raw)), "SHP-002")[0].outcome == Outcome.PASS
    raw["bill_of_lading"]["gross_weight_kg"]["value"] = "2100.0"
    assert by_rule(shipment_check(build(raw)), "SHP-002")[0].outcome == Outcome.FAIL


def test_net_above_gross(raw):
    raw["packing_list"]["net_weight_kg"]["value"] = "2100"
    assert by_rule(shipment_check(build(raw)), "SHP-003")[0].outcome == Outcome.FAIL


def test_missing_bl_document(raw):
    raw.pop("bill_of_lading")
    fs = shipment_check(build(raw))
    f = by_rule(fs, "SHP-010", "BILL_OF_LADING")[0]
    assert f.outcome == Outcome.FAIL and f.reason_code == "missing_document"


def test_missing_invoice_is_critical(raw):
    raw.pop("invoice")
    f = by_rule(shipment_check(build(raw)), "SHP-010", "INVOICE")[0]
    assert f.severity == Severity.CRITICAL


def test_co_only_when_required(raw):
    assert not by_rule(shipment_check(build(raw)), "SHP-010", "CERT_OF_ORIGIN")
    raw["config"] = {"co_required": True}
    assert by_rule(shipment_check(build(raw)), "SHP-010", "CERT_OF_ORIGIN")[0].outcome == Outcome.FAIL
    raw["supporting_docs"] = [{"doc_id": "doc-co-1", "tenant_id": raw["tenant_id"], "doc_type": "CERT_OF_ORIGIN"}]
    assert by_rule(shipment_check(build(raw)), "SHP-010", "CERT_OF_ORIGIN")[0].outcome == Outcome.PASS


def test_consignee_variants(raw):
    # legal-form noise only -> pass
    raw["bill_of_lading"]["consignee"]["value"] = "Harbour-Line Trading Co., Ltd"
    assert by_rule(shipment_check(build(raw)), "SHP-004")[0].outcome == Outcome.PASS
    # different entity -> fail
    raw["bill_of_lading"]["consignee"]["value"] = "Pacific Star Logistics HK"
    assert by_rule(shipment_check(build(raw)), "SHP-004")[0].outcome == Outcome.FAIL


def test_consignee_country_is_not_ignored(raw):
    raw["packing_list"]["consignee"]["value"] = "Harbour Line Trading Vietnam"
    f = by_rule(shipment_check(build(raw)), "SHP-004")[0]
    assert f.outcome != Outcome.PASS


def test_shipment_ref_and_invoice_ref_mismatch(raw):
    raw["bill_of_lading"]["shipment_ref"]["value"] = "HPH-HKG-2612"
    raw["packing_list"]["invoice_ref"]["value"] = "INV-APG-2600"
    fs = shipment_check(build(raw))
    assert by_rule(fs, "SHP-005", "shipment_ref")[0].outcome == Outcome.FAIL
    assert by_rule(fs, "SHP-005", "pl_invoice_ref")[0].outcome == Outcome.FAIL


def test_pl_qty_vs_invoice(raw):
    raw["packing_list"]["lines"][1]["qty"]["value"] = "1100"
    f = by_rule(shipment_check(build(raw)), "SHP-006", "PL-220")[0]
    assert f.outcome == Outcome.FAIL and f.expected == "1200" and f.actual == "1100"


def test_unitemised_pl_is_info_only(raw):
    raw["packing_list"]["lines"] = []
    f = by_rule(shipment_check(build(raw)), "SHP-006")[0]
    assert f.outcome == Outcome.ABSTAIN and f.severity == Severity.INFO


def test_draft_bl_needs_review(raw):
    raw["bill_of_lading"]["is_draft"] = True
    assert by_rule(shipment_check(build(raw)), "SHP-011")[0].outcome == Outcome.ABSTAIN


def test_missing_packages_abstains(raw):
    raw["bill_of_lading"]["packages"] = {"value": None}
    f = by_rule(shipment_check(build(raw)), "SHP-001")[0]
    assert f.outcome == Outcome.ABSTAIN and f.reason_code == "missing_field"
