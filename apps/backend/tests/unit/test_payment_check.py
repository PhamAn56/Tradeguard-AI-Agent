"""E03 DoD: account change, missing baseline, legitimate verified change; never claims fraud."""

from conftest import build, by_rule, not_pass
from app.engines.risk_scoring.aggregate import decide
from app.engines.payment_risk.payment_check import payment_check
from app.schemas.transaction import Outcome, ReadinessStatus, Severity


def _change(raw, **kw):
    raw["payment_instruction"]["account_number"]["value"] = "1903 5566 7788 99"
    raw["payment_instruction"]["swift"]["value"] = "VTCBVNVX"
    ch = {"supplier_id": "SUP-VN-ANPHU", "new_account_number": "19035566778899", "new_swift": "VTCBVNVX"}
    ch.update(kw)
    raw["beneficiary_changes"] = [ch]


def test_clean(raw):
    assert not_pass(payment_check(build(raw))) == []


def test_missing_baseline_blocks(raw):
    raw.pop("verified_beneficiary")
    ctx = build(raw)
    fs = payment_check(ctx)
    f = by_rule(fs, "PAY-001")[0]
    assert f.outcome == Outcome.FAIL and f.severity == Severity.CRITICAL
    assert not by_rule(fs, "PAY-002")  # nothing compared against a non-existent baseline
    assert decide(ctx, fs).status == ReadinessStatus.BLOCKED


def test_baseline_of_other_supplier(raw):
    raw["verified_beneficiary"]["supplier_id"] = "SUP-VN-OTHER"
    assert by_rule(payment_check(build(raw)), "PAY-001")[0].outcome == Outcome.FAIL


def test_account_changed_without_request(raw):
    raw["payment_instruction"]["account_number"]["value"] = "1903 5566 7788 99"
    ctx = build(raw)
    fs = payment_check(ctx)
    f = by_rule(fs, "PAY-002")[0]
    assert f.outcome == Outcome.FAIL and f.reason_code == "account_changed"
    assert "fraud" not in f.message.lower()
    # account numbers are masked in findings (data minimisation)
    assert f.actual.endswith("8899") and "1903" not in f.actual
    d = decide(ctx, fs)
    assert d.status == ReadinessStatus.BLOCKED and len(d.callback_checklist) >= 5


def test_unverified_change_blocks(raw):
    _change(raw, callback_done=False)
    f = by_rule(payment_check(build(raw)), "PAY-002")[0]
    assert f.outcome == Outcome.FAIL and f.reason_code == "unverified_change"


def test_change_verified_with_contact_from_email_is_rejected(raw):
    _change(raw, callback_done=True, approved_by="cfo@harbourline.hk", callback_phone_source="email signature")
    f = by_rule(payment_check(build(raw)), "PAY-002")[0]
    assert f.outcome == Outcome.FAIL and f.reason_code == "invalid_verification"


def test_properly_verified_change_passes(raw):
    _change(raw, callback_done=True, approved_by="cfo@harbourline.hk", callback_phone_source="master")
    ctx = build(raw)
    fs = payment_check(ctx)
    assert by_rule(fs, "PAY-002")[0].reason_code == "verified_change"
    assert by_rule(fs, "PAY-004")[0].outcome == Outcome.PASS  # new SWIFT taken from verified change
    assert decide(ctx, fs).status == ReadinessStatus.READY


def test_swift_8_vs_11_chars(raw):
    raw["payment_instruction"]["swift"]["value"] = "BFTVVNVXXXX"
    assert by_rule(payment_check(build(raw)), "PAY-004")[0].outcome == Outcome.PASS


def test_lookalike_vs_unknown_domain(raw):
    raw["payment_instruction"]["sender_email"] = "accounts@anphu-garment.com.vn"
    f = by_rule(payment_check(build(raw)), "PAY-007")[0]
    assert f.reason_code == "lookalike_domain" and f.severity == Severity.CRITICAL
    raw["payment_instruction"]["sender_email"] = "anphu.accounts@gmail.com"
    f = by_rule(payment_check(build(raw)), "PAY-007")[0]
    assert f.reason_code == "unknown_domain" and f.severity == Severity.MAJOR


def test_name_mismatch(raw):
    raw["payment_instruction"]["beneficiary_name"]["value"] = "Phuoc Thanh Trading Co"
    assert by_rule(payment_check(build(raw)), "PAY-003")[0].outcome == Outcome.FAIL


def test_amount_full_total_despite_deposit(raw):
    raw["payment_instruction"]["amount"]["value"] = "18850.00"
    f = by_rule(payment_check(build(raw)), "PAY-006")[0]
    assert f.outcome == Outcome.FAIL and "deposit" in f.message and f.expected == "13195.00"


def test_deposit_not_confirmed(raw):
    raw["payment_terms"]["deposit_received"] = None
    assert by_rule(payment_check(build(raw)), "PAY-008")[0].outcome == Outcome.ABSTAIN


def test_currency_mismatch(raw):
    raw["payment_instruction"]["currency"]["value"] = "HKD"
    assert by_rule(payment_check(build(raw)), "PAY-005")[0].outcome == Outcome.FAIL


def test_unreadable_account_blocks(raw):
    raw["payment_instruction"]["account_number"] = {"value": "0071001234567", "confidence": 0.5}
    ctx = build(raw)
    fs = payment_check(ctx)
    assert by_rule(fs, "PAY-002")[0].outcome == Outcome.ABSTAIN
    assert decide(ctx, fs).status == ReadinessStatus.BLOCKED  # critical + not verified


def test_no_instruction_pays_master(raw):
    raw.pop("payment_instruction")
    assert not_pass(payment_check(build(raw))) == []
