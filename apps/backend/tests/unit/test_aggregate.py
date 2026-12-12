"""E04: dedupe, consistent status, no LLM in the decision."""

from conftest import build
from app.engines.risk_scoring.aggregate import decide, dedupe
from app.schemas.transaction import Evidence, Finding, Outcome, ReadinessStatus, Severity


def F(rule, outcome, sev, subject=None, doc="d1"):
    return Finding(rule_id=rule, rule_version="1", check="document", outcome=outcome, severity=sev,
                   message=rule, subject=subject, evidence=[Evidence(doc_id=doc)])


def test_dedupe_keeps_worst_and_merges_evidence():
    fs = dedupe([F("DOC-023", Outcome.PASS, Severity.INFO, "l1", "a"),
                 F("DOC-023", Outcome.FAIL, Severity.MAJOR, "l1", "b"),
                 F("DOC-023", Outcome.ABSTAIN, Severity.MAJOR, "l1", "c")])
    assert len(fs) == 1 and fs[0].outcome == Outcome.FAIL
    assert {e.doc_id for e in fs[0].evidence} == {"a", "b", "c"}


def test_status_precedence(raw):
    ctx = build(raw)
    assert decide(ctx, [F("X", Outcome.PASS, Severity.INFO)]).status == ReadinessStatus.READY
    assert decide(ctx, [F("DOC-023", Outcome.FAIL, Severity.MINOR)]).status == ReadinessStatus.NEEDS_REVIEW
    assert decide(ctx, [F("DOC-020", Outcome.ABSTAIN, Severity.MAJOR)]).status == ReadinessStatus.NEEDS_REVIEW
    # abstain on a critical rule = cannot verify something critical -> blocked
    assert decide(ctx, [F("PAY-002", Outcome.ABSTAIN, Severity.CRITICAL)]).status == ReadinessStatus.BLOCKED
    assert decide(ctx, [F("DOC-020", Outcome.ABSTAIN, Severity.MAJOR),
                        F("DOC-026", Outcome.FAIL, Severity.CRITICAL)]).status == ReadinessStatus.BLOCKED


def test_info_abstain_does_not_trigger_review(raw):
    d = decide(build(raw), [F("SHP-006", Outcome.ABSTAIN, Severity.INFO)])
    assert d.status == ReadinessStatus.READY


def test_findings_sorted_worst_first(raw):
    d = decide(build(raw), [F("A", Outcome.PASS, Severity.INFO), F("B", Outcome.FAIL, Severity.CRITICAL),
                            F("C", Outcome.ABSTAIN, Severity.MAJOR)])
    assert [f.rule_id for f in d.findings] == ["B", "C", "A"]
    assert d.counts["fail"] == 1 and d.counts["severity_critical"] == 1


def test_decision_is_deterministic(raw):
    from app.engines.matching.document_check import document_check
    from app.engines.payment_risk.payment_check import payment_check
    from app.engines.verification.shipment_check import shipment_check
    raw["bill_of_lading"]["packages"]["value"] = 119
    ctx = build(raw)
    runs = [decide(ctx, document_check(ctx) + shipment_check(ctx) + payment_check(ctx)).model_dump_json()
            for _ in range(3)]
    assert runs[0] == runs[1] == runs[2]
