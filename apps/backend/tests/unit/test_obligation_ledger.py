"""S4-02: Obligation Ledger -- six obligations, created PENDING, filled from findings."""

import pytest

from conftest import build
from app.engines.matching.document_check import document_check
from app.engines.payment_risk.payment_check import payment_check
from app.engines.verification.shipment_check import shipment_check
from app.policies import catalog, ledger as L
from app.policies.applicability import applicable_rules
from app.policies.catalog import Obligation
from app.policies.ledger import ObligationStatus as ST
from app.schemas.transaction import DocType, Evidence, Finding, Outcome, Severity

HASH = "sha256-test-context"


def F(code, outcome=Outcome.PASS, sev=None, subject=None, doc="d1"):
    if sev is None:
        sev = Severity.INFO if outcome == Outcome.PASS else Severity.MAJOR
    return Finding(rule_id=code, rule_version="1", check="test", outcome=outcome, severity=sev,
                   message=f"{code} {outcome.value}", subject=subject, evidence=[Evidence(doc_id=doc)])


def code(spec):
    """Code a check tool emits for this rule: the V1 code, or the v2 id for new rules."""
    return spec.v1_code or spec.rule_id


def applicable_specs(ledger, obl):
    return [catalog.get(r.rule_id) for r in ledger.get(obl).rule_results if r.applicable]


def findings_for(ledger, obl, outcome_for=lambda spec: Outcome.PASS):
    """One finding per applicable rule and per expected subject."""
    fs = []
    for r in ledger.get(obl).rule_results:
        if not r.applicable:
            continue
        spec = catalog.get(r.rule_id)
        for subj in r.expected_subjects or [None]:
            fs.append(F(code(spec), outcome_for(spec), subject=subj))
    return fs


def all_pass(ledger, obl):
    return findings_for(ledger, obl)


def result(ledger, rule_id):
    return ledger.rule(rule_id)


@pytest.fixture
def ctx(raw):
    return build(raw)


@pytest.fixture
def fresh(ctx):
    return L.new_ledger(ctx, HASH)


# ---- creation --------------------------------------------------------------------------------- #
def test_new_ledger_has_six_obligations_all_pending(fresh):
    assert [o.id for o in fresh.obligations] == list(Obligation)
    for o in fresh.obligations:
        assert o.status == ST.PENDING, o.id
        assert {r.status for r in o.rule_results} <= {ST.PENDING, ST.NOT_APPLICABLE}
        assert {r.rule_id for r in o.rule_results} == {s.rule_id for s in catalog.rules_for(o.id)}


def test_ledger_carries_context_hash_and_versions(fresh, ctx):
    assert fresh.context_hash == HASH
    assert fresh.catalog_version == catalog.CATALOG_VERSION
    assert (fresh.tenant_id, fresh.transaction_id) == (ctx.tenant_id, ctx.transaction_id)
    assert all(o.rule_version == catalog.CATALOG_VERSION for o in fresh.obligations)


def test_ledger_is_json_serialisable(fresh):
    d = fresh.model_dump(mode="json")
    assert d["obligations"][0]["id"] == "OBL-PR" and d["obligations"][0]["status"] == "PENDING"
    assert L.Ledger.model_validate(d) == fresh


# ---- per-obligation status (all six) ------------------------------------------------------------ #
@pytest.mark.parametrize("obl", list(Obligation))
def test_all_applicable_rules_pass_gives_passed(fresh, obl):
    assert L.apply_findings(fresh, all_pass(fresh, obl)).get(obl).status == ST.PASSED


@pytest.mark.parametrize("obl", list(Obligation))
def test_one_fail_gives_failed(fresh, obl):
    fs = all_pass(fresh, obl)
    fs[-1] = F(fs[-1].rule_id, Outcome.FAIL)
    assert L.apply_findings(fresh, fs).get(obl).status == ST.FAILED


@pytest.mark.parametrize("obl", list(Obligation))
def test_one_abstain_gives_abstain(fresh, obl):
    fs = all_pass(fresh, obl)
    fs[0] = F(fs[0].rule_id, Outcome.ABSTAIN)
    assert L.apply_findings(fresh, fs).get(obl).status == ST.ABSTAIN


@pytest.mark.parametrize("obl", list(Obligation))
def test_missing_result_keeps_obligation_pending(fresh, obl):
    """RULE-029: a rule that reports nothing is not 'passed'."""
    fs = all_pass(fresh, obl)
    led = L.apply_findings(fresh, fs[:-1])
    assert led.get(obl).status == ST.PENDING
    assert result(led, catalog.V1_TO_RULE.get(fs[-1].rule_id, fs[-1].rule_id)).status == ST.PENDING


@pytest.mark.parametrize("obl", list(Obligation))
def test_fail_outranks_pending(fresh, obl):
    fs = all_pass(fresh, obl)
    led = L.apply_findings(fresh, [F(fs[0].rule_id, Outcome.FAIL)])
    assert led.get(obl).status == ST.FAILED


@pytest.mark.parametrize("obl", [Obligation.COM, Obligation.SHP])
def test_waived_open_result_gives_waived(fresh, obl):
    spec = next(s for s in applicable_specs(fresh, obl) if s.waivable)
    fs = findings_for(fresh, obl, lambda s: Outcome.FAIL if s == spec else Outcome.PASS)
    led = L.waive(L.apply_findings(fresh, fs), spec.rule_id, "WV-1")
    assert led.get(obl).status == ST.WAIVED
    assert result(led, spec.rule_id).waiver_id == "WV-1"


@pytest.mark.parametrize("obl", list(Obligation))
def test_derive_not_applicable_when_every_rule_na(obl):
    rs = [L.RuleResult(rule_id=s.rule_id, status=ST.NOT_APPLICABLE) for s in catalog.rules_for(obl)]
    assert L.derive_status(rs) == ST.NOT_APPLICABLE


def test_derive_status_precedence():
    mk = lambda *ss: [L.RuleResult(rule_id=f"R{i}", status=s) for i, s in enumerate(ss)]
    assert L.derive_status([]) == ST.PENDING
    assert L.derive_status(mk(ST.PASSED, ST.PENDING, ST.ABSTAIN, ST.FAILED)) == ST.FAILED
    assert L.derive_status(mk(ST.PASSED, ST.PENDING, ST.ABSTAIN)) == ST.ABSTAIN
    assert L.derive_status(mk(ST.PASSED, ST.STALE, ST.PENDING)) == ST.STALE
    assert L.derive_status(mk(ST.PASSED, ST.NOT_APPLICABLE, ST.PENDING)) == ST.PENDING
    assert L.derive_status(mk(ST.PASSED, ST.NOT_APPLICABLE, ST.WAIVED)) == ST.WAIVED
    assert L.derive_status(mk(ST.PASSED, ST.NOT_APPLICABLE)) == ST.PASSED


# ---- applicability (BRD 9) --------------------------------------------------------------------- #
def test_no_payment_instruction_makes_instruction_rules_na(raw):
    raw["payment_instruction"] = None
    app = applicable_rules(build(raw))
    for rid in ("RULE-021", "RULE-022", "RULE-023", "RULE-026"):
        assert app[rid] is False, rid
    for rid in ("RULE-025", "RULE-036", "RULE-024", "RULE-020", "RULE-035"):
        assert app[rid] is True, rid
    led = L.new_ledger(build(raw), HASH)
    assert result(led, "RULE-021").status == ST.NOT_APPLICABLE
    assert result(led, "RULE-025").status == ST.PENDING


def test_sender_domain_rule_only_for_email(raw):
    raw["payment_instruction"]["channel"] = "portal"
    raw["payment_instruction"]["sender_email"] = None
    assert applicable_rules(build(raw))["RULE-026"] is False


def test_deposit_and_final_bl_conditions(raw):
    raw["payment_terms"]["deposit_pct"] = "0"
    raw.setdefault("config", {})["required_documents"] = [DocType.INVOICE.value]
    app = applicable_rules(build(raw))
    assert app["RULE-027"] is False and app["RULE-019"] is False


# ---- real V1 check tools on Case 1 (clean) ----------------------------------------------------- #
def test_clean_case_with_v1_tools(ctx):
    """Every V1 rule passes, but RULE-035/036 have no tool yet (S4-04): OBL-PR and OBL-AMT stay PENDING."""
    fs = document_check(ctx) + shipment_check(ctx) + payment_check(ctx)
    led = L.apply_findings(L.new_ledger(ctx, HASH), fs)
    for obl in (Obligation.BASE, Obligation.COM, Obligation.SHP, Obligation.BEN):
        assert led.get(obl).status == ST.PASSED, obl
        assert led.get(obl).evidence, f"{obl} should carry evidence"
    assert led.get(Obligation.PR).status == ST.PENDING
    assert led.get(Obligation.AMT).status == ST.PENDING
    assert result(led, "RULE-036").status == ST.PENDING
    assert result(led, "RULE-025").status == ST.PASSED


# ---- folding rules ------------------------------------------------------------------------------ #
def test_worst_outcome_wins_across_subjects(fresh):
    led = L.apply_findings(fresh, [F("DOC-023", subject="l1"), F("DOC-023", Outcome.ABSTAIN, subject="l2"),
                                   F("DOC-023", Outcome.FAIL, subject="l3"), F("DOC-023", subject="l4")])
    r = result(led, "RULE-008")
    assert r.status == ST.FAILED and len(r.messages) == 2


def test_v1_downgrade_is_not_inherited(fresh):
    led = L.apply_findings(fresh, [F("PAY-004", Outcome.ABSTAIN, Severity.MINOR)])
    assert result(led, "RULE-023").level == Severity.CRITICAL


def test_lookalike_escalation_is_kept(fresh):
    led = L.apply_findings(fresh, [F("PAY-007", Outcome.FAIL, Severity.CRITICAL)])
    assert result(led, "RULE-026").level == Severity.CRITICAL


def test_finding_on_na_rule_is_kept_for_audit_and_never_changes_status(raw):
    raw["payment_instruction"] = None
    led = L.new_ledger(build(raw), HASH)
    passed = L.apply_findings(led, [F("PAY-002")])
    assert result(passed, "RULE-021").status == ST.NOT_APPLICABLE
    assert [f.rule_id for f in result(passed, "RULE-021").out_of_scope] == ["PAY-002"]
    assert passed.policy_conflicts == []


def test_non_pass_on_na_rule_is_a_policy_conflict_not_a_failure(raw):
    raw["payment_instruction"] = None
    led = L.apply_findings(L.new_ledger(build(raw), HASH), [F("PAY-002", Outcome.FAIL, Severity.CRITICAL)])
    assert result(led, "RULE-021").status == ST.NOT_APPLICABLE
    assert [(c.rule_id, c.obligation, c.outcome) for c in led.policy_conflicts] == [
        ("RULE-021", Obligation.BEN, Outcome.FAIL)]


@pytest.mark.parametrize("tool,targets", [
    ("document_check", {Obligation.BASE, Obligation.COM}),
    ("shipment_check", {Obligation.SHP}),
    ("payment_check", {Obligation.BEN, Obligation.AMT}),
    ("mystery_tool", set(Obligation)),
])
def test_tool_failure_marks_its_obligations_critical(fresh, tool, targets):
    sys_f = F("SYS-001", Outcome.ABSTAIN, Severity.CRITICAL, subject=tool)
    led = L.apply_findings(fresh, [sys_f])
    for o in led.obligations:
        hit = [r for r in o.rule_results if r.rule_id == "RULE-028"]
        if o.id in targets:
            assert hit and hit[0].status == ST.ABSTAIN and hit[0].level == Severity.CRITICAL
            assert o.status == ST.ABSTAIN
        else:
            assert not hit


def test_tool_failure_accepts_v1_and_v2_codes(fresh):
    for c in ("SYS-001", "RULE-028"):
        led = L.apply_findings(fresh, [F(c, Outcome.ABSTAIN, Severity.CRITICAL, subject="payment_check")])
        r = next(x for x in led.get(Obligation.BEN).rule_results if x.rule_id == "RULE-028")
        assert r.status == ST.ABSTAIN and r.level == Severity.CRITICAL, c


def test_unknown_rule_is_rejected_not_dropped(fresh):
    with pytest.raises(L.UnknownRuleError):
        L.apply_findings(fresh, [F("XYZ-999", Outcome.FAIL)])
    with pytest.raises(L.UnknownRuleError):
        L.apply_findings(fresh, [F("RULE-033")])  # an invariant, not a check rule


def test_apply_findings_does_not_mutate_input(fresh):
    before = fresh.model_dump()
    L.apply_findings(fresh, [F("DOC-001", Outcome.FAIL, Severity.CRITICAL)])
    assert fresh.model_dump() == before


# ---- waiver guard -------------------------------------------------------------------------------- #
def test_waiver_refused_for_rule_without_w(fresh):
    led = L.apply_findings(fresh, [F("PAY-002", Outcome.FAIL, Severity.CRITICAL)])
    with pytest.raises(L.WaiverNotAllowedError):
        L.waive(led, "RULE-021", "WV-1")


def test_waiver_refused_when_result_not_open(fresh):
    with pytest.raises(L.WaiverNotAllowedError):
        L.waive(fresh, "RULE-004", "WV-1")  # still PENDING
    with pytest.raises(L.WaiverNotAllowedError):
        L.waive(L.apply_findings(fresh, [F("DOC-011")]), "RULE-004", "WV-1")  # already PASSED


def test_waiver_id_must_not_be_blank(fresh):
    led = L.apply_findings(fresh, [F("DOC-011", Outcome.FAIL)])
    for bad in ("", "   ", None):
        with pytest.raises(L.WaiverNotAllowedError):
            L.waive(led, "RULE-004", bad)


def test_cannot_waive_twice(fresh):
    led = L.waive(L.apply_findings(fresh, [F("DOC-011", Outcome.FAIL)]), "RULE-004", "WV-1")
    with pytest.raises(L.WaiverNotAllowedError):
        L.waive(led, "RULE-004", "WV-2")


def test_critical_open_result_is_never_waived(fresh):
    led = L.apply_findings(fresh, [F("DOC-011", Outcome.FAIL, Severity.CRITICAL)])
    with pytest.raises(L.WaiverNotAllowedError):
        L.waive(led, "RULE-004", "WV-1")


# ---- completeness per subject (BRD 9: every line and total checked) ----------------------------- #
def test_expected_subjects_cover_every_line(fresh, ctx):
    assert len(result(fresh, "RULE-008").expected_subjects) == len(ctx.invoice.lines)
    assert len(result(fresh, "RULE-006").expected_subjects) == len(ctx.po.lines)
    assert len(result(fresh, "RULE-017").expected_subjects) == len(ctx.packing_list.lines)
    assert result(fresh, "RULE-018").expected_subjects == [dt.value for dt in ctx.config.required_documents]


def test_rule_checked_on_some_lines_only_stays_pending(ctx):
    fs = document_check(ctx) + shipment_check(ctx) + payment_check(ctx)
    dropped = next(f for f in fs if f.rule_id == "DOC-023")
    led = L.apply_findings(L.new_ledger(ctx, HASH), [f for f in fs if f is not dropped])
    r = result(led, "RULE-008")
    assert r.status == ST.PENDING and r.missing_subjects == [dropped.subject]
    assert led.get(Obligation.COM).status == ST.PENDING and not led.get(Obligation.COM).complete


def test_line_found_wrong_by_another_rule_counts_as_checked(ctx):
    """An unmatched invoice line is not price-checked, but it is accounted for by RULE-005."""
    fs = document_check(ctx)
    line2 = result(L.new_ledger(ctx, HASH), "RULE-005").expected_subjects[1]
    fs = [f for f in fs if not (f.subject == line2 and f.rule_id in ("DOC-020", "DOC-022", "DOC-023"))]
    fs.append(F("DOC-020", Outcome.FAIL, subject=line2))
    led = L.apply_findings(L.new_ledger(ctx, HASH), fs)
    assert result(led, "RULE-008").status == ST.PASSED and result(led, "RULE-008").missing_subjects == []
    assert result(led, "RULE-005").status == ST.FAILED


def test_failed_obligation_can_still_be_incomplete(fresh):
    """Gate note: FAILED hides PENDING at obligation level; ``complete`` exposes it."""
    led = L.apply_findings(fresh, [F("DOC-011", Outcome.FAIL)])
    o = led.get(Obligation.COM)
    assert o.status == ST.FAILED and not o.complete
    assert any(r.status == ST.PENDING for r in o.rule_results)


def test_clean_case_obligations_are_complete(ctx):
    led = L.apply_findings(L.new_ledger(ctx, HASH), document_check(ctx) + shipment_check(ctx) + payment_check(ctx))
    for obl in (Obligation.BASE, Obligation.COM, Obligation.SHP, Obligation.BEN):
        assert led.get(obl).complete, obl


# ---- RULE-026: recorded channel first, unknown channel fail-closed ------------------------------ #
@pytest.mark.parametrize("channel,sender,applies", [
    ("email", None, True),
    (" EMAIL ", None, True),
    ("portal", "ap@supplier.example", False),  # recorded channel wins over a captured address
    ("letter", None, False),
    (None, "ap@supplier.example", True),
    (None, None, True),  # unknown channel: email cannot be ruled out
    ("", None, True),
])
def test_sender_domain_rule_follows_recorded_channel(raw, channel, sender, applies):
    raw["payment_instruction"]["channel"] = channel
    raw["payment_instruction"]["sender_email"] = sender
    assert applicable_rules(build(raw))["RULE-026"] is applies


def test_portal_instruction_with_sender_address_is_out_of_scope_not_failed(raw):
    raw["payment_instruction"]["channel"] = "portal"
    ctx = build(raw)
    led = L.apply_findings(L.new_ledger(ctx, HASH), payment_check(ctx))
    r = result(led, "RULE-026")
    assert r.status == ST.NOT_APPLICABLE and [f.rule_id for f in r.out_of_scope] == ["PAY-007"]


# ---- replay on the same snapshot and waiver history --------------------------------------------- #
def test_apply_findings_is_idempotent(ctx):
    fs = document_check(ctx) + shipment_check(ctx) + payment_check(ctx)
    once = L.apply_findings(L.new_ledger(ctx, HASH), fs)
    assert L.apply_findings(once, fs) == once


def test_replay_drops_results_not_reported_again(fresh):
    led = L.apply_findings(fresh, [F("DOC-011", Outcome.FAIL), F("SYS-001", Outcome.ABSTAIN, Severity.CRITICAL,
                                                                 subject="shipment_check")])
    again = L.apply_findings(led, [])
    assert result(again, "RULE-004").status == ST.PENDING
    assert all(r.rule_id != "RULE-028" for _, r in again.results())


def test_waiver_survives_replay_while_result_still_open(fresh):
    led = L.waive(L.apply_findings(fresh, [F("DOC-011", Outcome.FAIL)]), "RULE-004", "WV-1")
    again = L.apply_findings(led, [F("DOC-011", Outcome.FAIL)])
    r = result(again, "RULE-004")
    assert r.status == ST.WAIVED and r.waiver_id == "WV-1" and r.waived_status == ST.FAILED


def test_waiver_ends_when_replay_no_longer_needs_it(fresh):
    led = L.waive(L.apply_findings(fresh, [F("DOC-011", Outcome.FAIL)]), "RULE-004", "WV-1")
    for later in ([F("DOC-011")], [], [F("DOC-011", Outcome.FAIL, Severity.CRITICAL)]):
        r = result(L.apply_findings(led, later), "RULE-004")
        assert r.status != ST.WAIVED and r.waiver_id is None, later
        assert [w.waiver_id for w in r.waiver_history] == ["WV-1"]


def test_revoke_waiver_restores_open_result_and_keeps_history(fresh):
    led = L.waive(L.apply_findings(fresh, [F("DOC-011", Outcome.ABSTAIN)]), "RULE-004", "WV-1")
    r = result(L.revoke_waiver(led, "RULE-004", "snapshot changed"), "RULE-004")
    assert r.status == ST.ABSTAIN and r.waiver_id is None and r.waived_status is None
    assert [(w.waiver_id, w.ended) for w in r.waiver_history] == [("WV-1", "snapshot changed")]
    with pytest.raises(L.WaiverNotAllowedError):
        L.revoke_waiver(fresh, "RULE-004", "nothing to revoke")
