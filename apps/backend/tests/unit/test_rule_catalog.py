"""S4-01: Rule Catalog v2 is complete, consistent with V1 and with BRD v1.3 section 8/9."""

import csv
import io

import pytest

from app.engines import rules as v1
from app.policies import catalog
from app.policies.catalog import Closure, Condition, Obligation, RuleKind
from app.schemas.transaction import Severity

CHECK_RULES = [r for r in catalog.all_rules() if r.kind == RuleKind.CHECK]


def test_catalog_has_rule_001_to_040_exactly_once():
    ids = [r.rule_id for r in catalog.all_rules()]
    assert len(ids) == len(set(ids))
    assert set(ids) == {f"RULE-{i:03d}" for i in range(1, 41)}


def test_every_v1_code_maps_to_exactly_one_v2_rule():
    mapped = [r.v1_code for r in catalog.all_rules() if r.v1_code]
    assert len(mapped) == len(set(mapped)), "a V1 code is mapped twice"
    assert set(mapped) == set(v1.RULES), "every V1 rule must have a v2 id, and no unknown V1 code"
    for code in v1.RULES:
        assert catalog.from_v1(code).v1_code == code


def test_v2_levels_equal_v1_except_proposed_changes():
    for code, old in v1.RULES.items():
        new = catalog.from_v1(code)
        if new.proposed:
            assert new.level != old.severity
        else:
            assert new.level == old.severity, f"{new.rule_id} ({code}) changed level without a dagger"


def test_only_rule_025_is_raised_to_critical():
    assert [r.rule_id for r in catalog.all_rules() if r.proposed] == ["RULE-025"]
    assert catalog.get("RULE-025").level == Severity.CRITICAL


def test_every_check_rule_belongs_to_exactly_one_obligation():
    for r in CHECK_RULES:
        assert isinstance(r.obligation, Obligation), r.rule_id
        assert catalog.RULE_TO_OBL[r.rule_id] == r.obligation
        assert r.level in (Severity.CRITICAL, Severity.MAJOR, Severity.MINOR), r.rule_id
        assert r.closure and r.closure <= set(Closure), r.rule_id
    assert set(catalog.RULE_TO_OBL) == {r.rule_id for r in CHECK_RULES}


def test_every_obligation_has_rules():
    for obl in Obligation:
        assert catalog.rules_for(obl), obl


# BRD v1.3 section 8, transcribed independently of catalog.py: rule -> (obligation, level, closure).
_C, _M, _m = Severity.CRITICAL, Severity.MAJOR, Severity.MINOR
_PR, _BASE, _COM, _SHP, _AMT, _BEN = (Obligation.PR, Obligation.BASE, Obligation.COM, Obligation.SHP,
                                      Obligation.AMT, Obligation.BEN)
BRD_CHECK_RULES = {
    # 8.1 payment request and baseline
    "RULE-035": (_PR, _C, "S"),
    "RULE-001": (_BASE, _C, "S"),
    "RULE-002": (_BASE, _M, "SX"),
    # 8.2 commercial
    "RULE-003": (_COM, _C, "S"),
    "RULE-004": (_COM, _M, "SW"),
    "RULE-005": (_COM, _M, "SX"),
    "RULE-006": (_COM, _M, "S"),
    "RULE-007": (_COM, _M, "SX"),
    "RULE-008": (_COM, _M, "S"),
    "RULE-009": (_COM, _M, "S"),
    "RULE-010": (_COM, _M, "S"),
    "RULE-011": (_COM, _C, "S"),
    # 8.3 shipping
    "RULE-012": (_SHP, _M, "S"),
    "RULE-013": (_SHP, _M, "SW"),
    "RULE-014": (_SHP, _m, "S"),
    "RULE-015": (_SHP, _M, "SXW"),
    "RULE-016": (_SHP, _M, "SX"),
    "RULE-017": (_SHP, _M, "S"),
    "RULE-018": (_SHP, _M, "S"),
    "RULE-019": (_SHP, _M, "SW"),
    # 8.4 amount and beneficiary
    "RULE-020": (_BEN, _C, "S"),
    "RULE-021": (_BEN, _C, "S"),
    "RULE-022": (_BEN, _M, "SX"),
    "RULE-023": (_BEN, _C, "S"),
    "RULE-024": (_AMT, _M, "S"),
    "RULE-025": (_AMT, _C, "S"),  # C-dagger
    "RULE-026": (_BEN, _M, "X"),  # M / C for look-alike domain
    "RULE-027": (_AMT, _M, "SX"),
    "RULE-036": (_AMT, _C, "SX"),
}


def test_brd_table_covers_all_29_check_rules():
    assert len(BRD_CHECK_RULES) == 29
    assert set(BRD_CHECK_RULES) == {r.rule_id for r in CHECK_RULES}


@pytest.mark.parametrize("rule_id", sorted(BRD_CHECK_RULES))
def test_brd_obligation_mapping(rule_id):
    assert catalog.RULE_TO_OBL[rule_id] == BRD_CHECK_RULES[rule_id][0]


@pytest.mark.parametrize("rule_id", sorted(BRD_CHECK_RULES))
def test_brd_level(rule_id):
    assert catalog.get(rule_id).level == BRD_CHECK_RULES[rule_id][1]


@pytest.mark.parametrize("rule_id", sorted(BRD_CHECK_RULES))
def test_brd_closure(rule_id):
    assert catalog.get(rule_id).closure == {Closure(c) for c in BRD_CHECK_RULES[rule_id][2]}


def test_new_rules_035_036_are_mandatory_critical():
    for rid in ("RULE-035", "RULE-036"):
        r = catalog.get(rid)
        assert r.v1_code is None and r.kind == RuleKind.CHECK
        assert r.level == Severity.CRITICAL and r.mandatory


def test_waivable_rules_are_exactly_those_with_W():
    assert catalog.WAIVABLE_RULES == {"RULE-004", "RULE-013", "RULE-015", "RULE-019"}
    for r in catalog.all_rules():
        if r.kind != RuleKind.CHECK:
            assert not r.waivable, f"{r.rule_id}: system rules and invariants can never be waived"


def test_no_critical_rule_is_waivable():
    assert all(catalog.get(rid).level != Severity.CRITICAL for rid in catalog.WAIVABLE_RULES)


def test_applicability_without_payment_instruction():
    """BRD 9: no PI -> 021/022/023/026 not applicable; 025 and 036 stay mandatory."""
    for rid in ("RULE-021", "RULE-022", "RULE-023", "RULE-026"):
        assert Condition.PAYMENT_INSTRUCTION in catalog.get(rid).applies_when, rid
    for rid in ("RULE-025", "RULE-036", "RULE-035", "RULE-020"):
        assert catalog.get(rid).mandatory, rid
    assert Condition.INSTRUCTION_BY_EMAIL in catalog.get("RULE-026").applies_when
    assert catalog.get("RULE-027").applies_when == (Condition.DEPOSIT_REQUIRED,)
    assert catalog.get("RULE-019").applies_when == (Condition.FINAL_BL_REQUIRED,)


def test_lookalike_domain_escalates_rule_026_to_critical():
    r = catalog.get("RULE-026")
    assert r.level == Severity.MAJOR and r.escalated_level == Severity.CRITICAL


@pytest.mark.parametrize("finding_level", list(Severity))
def test_effective_level_never_below_catalog(finding_level):
    rank = {Severity.INFO: 0, Severity.MINOR: 1, Severity.MAJOR: 2, Severity.CRITICAL: 3}
    for r in CHECK_RULES:
        eff = catalog.effective_level(r, finding_level)
        assert rank[eff] >= rank[r.level], r.rule_id
        assert rank[eff] >= rank[finding_level], r.rule_id


def test_pending_v1_downgrades_are_not_inherited():
    assert catalog.PENDING_CONTROLLER_DOWNGRADES, "list the V1 downgrades for the Controller"
    for d in catalog.PENDING_CONTROLLER_DOWNGRADES:
        r = catalog.from_v1(d.v1_code)
        assert catalog.effective_level(r, d.v1_level) == r.level, d
    # escalation is kept: look-alike domain on RULE-026 stays Critical
    assert catalog.effective_level(catalog.get("RULE-026"), Severity.CRITICAL) == Severity.CRITICAL


def test_tool_failure_rule_and_tool_obligations():
    r = catalog.get("RULE-028")
    assert r.v1_code == "SYS-001" and r.level == Severity.CRITICAL and r.obligation is None
    covered = {o for obls in catalog.TOOL_OBLIGATIONS.values() for o in obls}
    assert covered == set(Obligation)  # amount_check (S4-04) feeds OBL-PR


def test_invariants_and_system_rules_have_no_obligation():
    for r in catalog.all_rules():
        if r.kind != RuleKind.CHECK:
            assert r.obligation is None and r.rule_id not in catalog.RULE_TO_OBL


def test_export_markdown_and_csv():
    md = catalog.render("md")
    assert catalog.CATALOG_VERSION in md and "DRAFT" in md
    assert "| RULE-025 | PAY-006 | check | OBL-AMT | C\u2020 | S |" in md
    rows = list(csv.DictReader(io.StringIO(catalog.render("csv"))))
    assert len(rows) == 40
    by_id = {r["rule_id"]: r for r in rows}
    assert by_id["RULE-015"]["closure"] == "S, X, W" and by_id["RULE-015"]["waivable"] == "yes"
    assert by_id["RULE-026"]["level"].startswith("M / C")
    for row in rows:
        assert row["catalog_version"] == catalog.CATALOG_VERSION
        assert row["catalog_status"] == catalog.CATALOG_STATUS
        assert row["rule_version"] == catalog.get(row["rule_id"]).version
    assert "pending Controller decision" in md and "RULE-023 (PAY-004)" in md
    with pytest.raises(ValueError):
        catalog.render("xlsx")
