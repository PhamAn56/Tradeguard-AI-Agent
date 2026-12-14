"""E01 DoD: clean / mismatch / partial / missing (+ ambiguity, units, confidence)."""

from decimal import Decimal

from conftest import build, by_rule, not_pass
from app.engines.matching.document_check import document_check
from app.schemas.transaction import Outcome, Severity


def test_clean_all_pass(raw):
    fs = document_check(build(raw))
    assert not_pass(fs) == []
    assert by_rule(fs, "DOC-001")[0].evidence[0].doc_version == 2


def test_price_mismatch_and_overbilling(raw):
    polo = raw["invoice"]["lines"][1]
    polo["unit_price"]["value"] = "5.95"
    polo["amount"]["value"] = "7140.00"
    raw["invoice"]["total"]["value"] = "19090.00"
    fs = document_check(build(raw))
    price = by_rule(fs, "DOC-023", "PL-220")[0]
    assert price.outcome == Outcome.FAIL and price.expected == "5.75" and price.actual == "5.95"
    assert price.evidence, "finding must carry source evidence"
    over = by_rule(fs, "DOC-026")[0]
    assert over.outcome == Outcome.FAIL and over.severity == Severity.CRITICAL
    # arithmetic itself is consistent -> no false alarm on DOC-024/025
    assert all(f.outcome == Outcome.PASS for f in by_rule(fs, "DOC-024") + by_rule(fs, "DOC-025"))


def test_line_amount_arithmetic_error(raw):
    raw["invoice"]["lines"][0]["amount"]["value"] = "6440.00"
    raw["invoice"]["total"]["value"] = "18890.00"
    fs = document_check(build(raw))
    f = by_rule(fs, "DOC-024", "TS-100")[0]
    assert f.outcome == Outcome.FAIL and f.expected == "6400.00"


def test_partial_shipment_allowed_is_not_an_error(raw):
    inv = raw["invoice"]
    inv["lines"][2]["qty"]["value"] = "150"
    inv["lines"][2]["amount"]["value"] = "2775.00"
    inv["total"]["value"] = "16075.00"
    fs = document_check(build(raw))
    jk = by_rule(fs, "DOC-021", "JK-310")[0]
    assert jk.outcome == Outcome.PASS and jk.reason_code == "partial_shipment"
    assert not_pass(fs) == []


def test_partial_shipment_not_allowed(raw):
    raw["config"] = {"partial_shipment_allowed": False}
    inv = raw["invoice"]
    inv["lines"] = inv["lines"][:2]
    inv["total"]["value"] = "13300.00"
    fs = document_check(build(raw))
    f = by_rule(fs, "DOC-021", "JK-310")[0]
    assert f.outcome == Outcome.FAIL


def test_second_partial_respects_prior_billing(raw):
    raw["prior_invoiced_qty"] = {"1": "1500"}  # 1500 of 2000 T-shirts billed earlier
    fs = document_check(build(raw))
    f = by_rule(fs, "DOC-021", "PO line 1")[0]
    assert f.outcome == Outcome.FAIL and f.expected == "<= 500"


def test_missing_field_abstains_not_fails(raw):
    raw["invoice"]["lines"][0]["unit_price"] = {"value": None}
    raw["invoice"]["currency"] = {"value": None}
    fs = document_check(build(raw))
    assert by_rule(fs, "DOC-023", "TS-100")[0].outcome == Outcome.ABSTAIN
    assert by_rule(fs, "DOC-023", "TS-100")[0].reason_code == "missing_field"
    assert by_rule(fs, "DOC-010")[0].outcome == Outcome.ABSTAIN
    assert not [f for f in fs if f.outcome == Outcome.FAIL]


def test_low_confidence_abstains(raw):
    raw["invoice"]["lines"][1]["unit_price"]["value"] = "5.95"
    raw["invoice"]["lines"][1]["unit_price"]["confidence"] = 0.41
    fs = document_check(build(raw))
    f = by_rule(fs, "DOC-023", "PL-220")[0]
    assert f.outcome == Outcome.ABSTAIN and f.reason_code == "low_confidence"


def test_unapproved_po_is_never_used_as_baseline(raw):
    raw["po"]["approved"] = False
    fs = document_check(build(raw))
    assert len(fs) == 1 and fs[0].rule_id == "DOC-001" and fs[0].outcome == Outcome.FAIL


def test_unknown_line_and_alias_match(raw):
    raw["po"]["lines"][0]["aliases"] = ["HL-TEE-01"]
    raw["invoice"]["lines"][0]["sku"] = "HL-TEE-01"  # buyer code on invoice
    raw["invoice"]["lines"][0]["line_id"] = None
    raw["invoice"]["lines"].append({"sku": "XX-999", "qty": "1", "unit": "PCS", "unit_price": "1", "amount": "1.00"})
    raw["invoice"]["total"]["value"] = "18851.00"
    fs = document_check(build(raw))
    assert by_rule(fs, "DOC-020", "HL-TEE-01")[0].outcome == Outcome.PASS
    assert by_rule(fs, "DOC-020", "XX-999")[0].outcome == Outcome.FAIL


def test_ambiguous_sku_goes_to_review(raw):
    dup = dict(raw["po"]["lines"][0], line_id="9")
    raw["po"]["lines"].append(dup)
    raw["invoice"]["lines"][0]["line_id"] = None
    fs = document_check(build(raw))
    f = by_rule(fs, "DOC-020", "TS-100")[0]
    assert f.outcome == Outcome.ABSTAIN and f.reason_code == "ambiguous"


def test_line_id_conflict_with_sku(raw):
    raw["invoice"]["lines"][0]["sku"] = "JK-310"  # line 1 on invoice but jacket SKU
    fs = document_check(build(raw))
    assert by_rule(fs, "DOC-020", "inv line 1")[0].reason_code == "ambiguous"


def test_unit_conversion_dozen(raw):
    tee = raw["invoice"]["lines"][0]
    tee["qty"]["value"] = "2000"
    tee["unit"]["value"] = "pcs"
    raw["invoice"]["lines"][1].update(
        {"qty": "100", "unit": "DOZEN", "unit_price": "69.00", "amount": "6900.00"}
    )
    fs = document_check(build(raw))
    assert by_rule(fs, "DOC-023", "inv line 2")[0].outcome == Outcome.PASS
    assert by_rule(fs, "DOC-021", "PL-220")[0].outcome == Outcome.PASS
    assert "converted" in by_rule(fs, "DOC-022", "inv line 2")[0].message


def test_incompatible_unit(raw):
    raw["invoice"]["lines"][2]["unit"]["value"] = "KG"
    fs = document_check(build(raw))
    assert by_rule(fs, "DOC-022", "JK-310")[0].outcome == Outcome.FAIL
    assert by_rule(fs, "DOC-021", "JK-310")[0].outcome == Outcome.ABSTAIN


def test_split_invoice_lines_are_summed(raw):
    tee = raw["invoice"]["lines"][0]
    a = {**tee, "qty": "1200", "amount": "3840.00", "line_id": None}
    b = {**tee, "qty": "1000", "amount": "3200.00", "line_id": None}  # 2200 > 2000
    raw["invoice"]["lines"] = [a, b] + raw["invoice"]["lines"][1:]
    raw["invoice"]["total"]["value"] = "19490.00"
    fs = document_check(build(raw))
    f = by_rule(fs, "DOC-021", "PO line 1")[0]
    assert f.outcome == Outcome.FAIL and f.actual == "2200"


def test_currency_and_incoterms(raw):
    raw["invoice"]["currency"]["value"] = "HKD"
    raw["invoice"]["incoterms"]["value"] = "CIF Hong Kong"
    fs = document_check(build(raw))
    assert by_rule(fs, "DOC-010")[0].outcome == Outcome.FAIL
    assert by_rule(fs, "DOC-011")[0].outcome == Outcome.FAIL


def test_incoterms_place_spelling_is_review_not_fail(raw):
    raw["invoice"]["incoterms"]["value"] = "FOB Cat Lai"
    fs = document_check(build(raw))
    assert by_rule(fs, "DOC-011")[0].outcome == Outcome.ABSTAIN


def test_decimal_no_float_drift(raw):
    # 3 x 0.10 must equal 0.30 exactly
    raw["invoice"]["lines"].append({"sku": "TS-100", "qty": "3", "unit": "PCS", "unit_price": "0.10",
                                    "amount": "0.30"})
    fs = document_check(build(raw))
    assert all(f.outcome == Outcome.PASS for f in by_rule(fs, "DOC-024"))
    assert Decimal("0.1") * 3 == Decimal("0.3")
