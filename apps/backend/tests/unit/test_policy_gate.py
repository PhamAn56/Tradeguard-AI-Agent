"""S4-03: independent Policy Gate (BRD v1.3 section 7 + RULE-028) and BUG-07.

The Gate reads the ledger at rule level and never calls an LLM. READY happens only when every
applicable rule is PASSED / WAIVED / NOT_APPLICABLE and the run did not end in SYSTEM_FAILURE.
"""

import itertools

import pytest

from conftest import build
from app.engines.risk_scoring.aggregate import decide
from app.policies import catalog, ledger as L
from app.policies.catalog import Obligation
from app.policies.gate import GateResult, gate, stop_reason_from_halt
from app.policies.ledger import ObligationStatus as ST
from app.schemas.transaction import Evidence, Finding, Outcome, ReadinessStatus, Severity, StopReason

RS = ReadinessStatus
SR = StopReason
HASH = "sha256-test-context"
C, M = Severity.CRITICAL, Severity.MAJOR
NON_FATAL_STOPS = [s for s in StopReason if s != SR.SYSTEM_FAILURE]


# ---- builders: hand-made ledgers so each state is set directly ------------------------------- #
def rr(rule_id, status, level=M, missing=()):
    return L.RuleResult(rule_id=rule_id, status=status, level=level, applicable=status != ST.NOT_APPLICABLE,
                        expected_subjects=list(missing), missing_subjects=list(missing))


def ledger_of(per_obl, conflicts=()):
    """per_obl: {Obligation: [RuleResult]}; obligations not given get one PASSED rule."""
    entries = []
    for obl in Obligation:
        results = per_obl.get(obl, [rr(f"X-{obl.value}", ST.PASSED)])
        entries.append(L.ObligationEntry(id=obl, status=L.derive_status(results), rule_results=results))
    return L.Ledger(tenant_id="t", transaction_id="TX", context_hash=HASH, obligations=entries,
                    policy_conflicts=list(conflicts))


def single(status, level=M, missing=()):
    return ledger_of({Obligation.COM: [rr("RULE-003", status, level, missing)]})


def status_of(led, stop=None):
    res = gate(led, stop)
    assert isinstance(res, GateResult)
    return res.status


# ---- step 1: empty or incomplete ledger -> NOT_ASSESSED -------------------------------------- #
def test_empty_ledger_is_not_assessed():
    led = L.Ledger(tenant_id="t", transaction_id="TX", context_hash=HASH, obligations=[])
    assert status_of(led) == RS.NOT_ASSESSED
    assert status_of(led, SR.GOAL_COMPLETED) == RS.NOT_ASSESSED


@pytest.mark.parametrize("missing", list(Obligation))
def test_missing_obligation_is_not_assessed(missing):
    led = ledger_of({})
    led.obligations = [o for o in led.obligations if o.id != missing]
    assert status_of(led, SR.GOAL_COMPLETED) == RS.NOT_ASSESSED


def test_obligation_without_any_rule_is_not_assessed():
    led = ledger_of({Obligation.SHP: []})
    assert status_of(led, SR.GOAL_COMPLETED) == RS.NOT_ASSESSED


def test_reasons_explain_the_decision():
    led = L.Ledger(tenant_id="t", transaction_id="TX", context_hash=HASH, obligations=[])
    assert gate(led).reasons and all(isinstance(r, str) for r in gate(led).reasons)


# ---- step 2: Critical open, SYSTEM_FAILURE, policy conflict -> BLOCKED ------------------------ #
@pytest.mark.parametrize("status", [ST.FAILED, ST.ABSTAIN, ST.STALE])
def test_critical_open_is_blocked(status):
    assert status_of(single(status, C)) == RS.BLOCKED


def test_critical_pending_is_not_assessed_not_blocked():
    # PENDING is "not yet checked", not an open finding (step 3, not step 2)
    assert status_of(single(ST.PENDING, C)) == RS.NOT_ASSESSED


def test_critical_failed_beside_pending_is_blocked():
    """Step 2 comes before step 3: a Critical FAIL is reported even while other rules are PENDING."""
    led = ledger_of({Obligation.BASE: [rr("RULE-001", ST.FAILED, C)],
                     Obligation.COM: [rr("RULE-005", ST.PENDING)]})
    assert status_of(led) == RS.BLOCKED


def test_critical_pending_with_critical_failed_elsewhere_is_blocked():
    led = ledger_of({Obligation.BASE: [rr("RULE-001", ST.PENDING, C)],
                     Obligation.COM: [rr("RULE-003", ST.FAILED, C)]})
    assert status_of(led) == RS.BLOCKED


def test_system_failure_is_blocked_even_when_everything_passed():
    assert status_of(ledger_of({}), SR.SYSTEM_FAILURE) == RS.BLOCKED


def test_policy_conflict_is_blocked_like_a_system_failure():
    conflict = L.PolicyConflict(rule_id="RULE-026", obligation=Obligation.BEN, finding_rule_id="PAY-005",
                                outcome=Outcome.FAIL, severity=M, message="engine and policy disagree")
    led = ledger_of({}, conflicts=[conflict])
    res = gate(led, SR.GOAL_COMPLETED)
    assert res.status == RS.BLOCKED
    assert any("RULE-026" in r for r in res.reasons)


def test_non_critical_open_is_not_blocked():
    assert status_of(single(ST.FAILED, M)) == RS.NEEDS_REVIEW


# ---- step 3: PENDING or missing subjects -> NOT_ASSESSED -------------------------------------- #
def test_pending_rule_is_not_assessed():
    assert status_of(single(ST.PENDING)) == RS.NOT_ASSESSED


def test_missing_subject_is_not_assessed_even_if_rule_passed():
    assert status_of(single(ST.PASSED, M, missing=["invoice:L2"])) == RS.NOT_ASSESSED


def test_failed_hides_pending_at_obligation_level_but_not_for_the_gate():
    """OBL status is FAILED (worst open state) yet one rule never reported: Gate must see the PENDING."""
    led = ledger_of({Obligation.COM: [rr("RULE-005", ST.FAILED, M), rr("RULE-006", ST.PENDING, M)]})
    assert led.get(Obligation.COM).status == ST.FAILED
    assert status_of(led) == RS.NOT_ASSESSED


def test_not_applicable_pending_like_state_is_ignored():
    led = ledger_of({Obligation.COM: [rr("RULE-003", ST.PASSED), rr("RULE-004", ST.NOT_APPLICABLE)]})
    assert status_of(led) == RS.READY


# ---- step 4: anything else open -> NEEDS_REVIEW ------------------------------------------------ #
@pytest.mark.parametrize("status", [ST.FAILED, ST.ABSTAIN, ST.STALE])
def test_non_critical_open_needs_review(status):
    assert status_of(single(status, M)) == RS.NEEDS_REVIEW


# ---- step 5: READY ------------------------------------------------------------------------------ #
@pytest.mark.parametrize("status", [ST.PASSED, ST.WAIVED, ST.NOT_APPLICABLE])
def test_closed_rules_give_ready(status):
    led = ledger_of({Obligation.COM: [rr("RULE-003", status), rr("RULE-004", ST.PASSED)]})
    assert status_of(led) == RS.READY


# ---- stop reasons never make the result better ------------------------------------------------ #
@pytest.mark.parametrize("stop", [SR.BUDGET_EXHAUSTED, SR.NO_PROGRESS, SR.POLICY_DENIED,
                                  SR.WAITING_FOR_EVIDENCE, SR.WAITING_FOR_HUMAN])
def test_interrupted_run_with_pending_is_never_ready(stop):
    assert status_of(single(ST.PENDING), stop) != RS.READY
    assert status_of(single(ST.PENDING), stop) == RS.NOT_ASSESSED


@pytest.mark.parametrize("stop", NON_FATAL_STOPS)
def test_critical_failed_stays_blocked_under_every_non_fatal_stop_reason(stop):
    led = ledger_of({Obligation.BASE: [rr("RULE-001", ST.FAILED, C)], Obligation.COM: [rr("RULE-005", ST.PENDING)]})
    assert status_of(led, stop) == RS.BLOCKED


def test_no_stop_reason_behaves_like_goal_completed():
    for st in ST:
        led = single(st)
        assert status_of(led, None) == status_of(led, SR.GOAL_COMPLETED)


def test_unknown_stop_reason_fails_closed():
    assert status_of(ledger_of({}), "something_new") == RS.BLOCKED


def test_stop_reason_accepts_its_string_value():
    assert status_of(ledger_of({}), "SYSTEM_FAILURE") == RS.BLOCKED
    assert status_of(ledger_of({}), "GOAL_COMPLETED") == RS.READY


# ---- exhaustive: READY iff every rule closed and not SYSTEM_FAILURE ---------------------------- #
CASES = [(s, lvl, miss) for s in ST for lvl in (C, M) for miss in (False, True)]
CLOSED = {ST.PASSED, ST.WAIVED, ST.NOT_APPLICABLE}


def _ledger_from(combo):
    per = {}
    for obl, (s, lvl, miss) in zip((Obligation.BASE, Obligation.COM, Obligation.SHP), combo):
        per[obl] = [rr(f"R-{obl.value}", s, lvl, ["subj"] if miss else ())]
    return ledger_of(per)


def test_exhaustive_ready_iff_all_closed_and_no_system_failure():
    checked = 0
    for combo in itertools.product(CASES, repeat=3):
        led = _ledger_from(combo)
        # missing subjects on a NOT_APPLICABLE rule are not required (rule does not apply)
        all_closed = all(s in CLOSED and not (miss and s != ST.NOT_APPLICABLE) for s, _, miss in combo)
        for stop in [None, *SR]:
            expect_ready = all_closed and stop != SR.SYSTEM_FAILURE
            got = gate(led, stop).status
            assert (got == RS.READY) == expect_ready, (combo, stop, got)
            checked += 1
    assert checked == len(CASES) ** 3 * (len(SR) + 1)


def test_exhaustive_non_fatal_stop_reason_never_changes_the_result():
    for combo in itertools.product(CASES, repeat=2):
        led = _ledger_from([*combo, (ST.PASSED, M, False)])
        base = gate(led, None).status
        assert all(gate(led, s).status == base for s in NON_FATAL_STOPS), combo


def test_exhaustive_system_failure_always_blocks_complete_ledger():
    for combo in itertools.product(CASES, repeat=3):
        assert gate(_ledger_from(combo), SR.SYSTEM_FAILURE).status == RS.BLOCKED, combo


# ---- real ledgers ------------------------------------------------------------------------------ #
def F(code, outcome=Outcome.PASS, sev=None, subject=None):
    sev = sev or (Severity.INFO if outcome == Outcome.PASS else M)
    return Finding(rule_id=code, rule_version="1", check="test", outcome=outcome, severity=sev,
                   message=f"{code} {outcome.value}", subject=subject, evidence=[Evidence(doc_id="d1")])


def all_findings(led, outcome_for=lambda spec: Outcome.PASS):
    out = []
    for obl in Obligation:
        for r in led.get(obl).rule_results:
            if not r.applicable:
                continue
            spec = catalog.get(r.rule_id)
            for subj in r.expected_subjects or [None]:
                out.append(F(spec.v1_code or spec.rule_id, outcome_for(spec), subject=subj))
    return out


@pytest.fixture
def fresh(raw):
    return L.new_ledger(build(raw), HASH)


def test_fresh_ledger_is_not_assessed(fresh):
    assert status_of(fresh) == RS.NOT_ASSESSED


def test_real_ledger_all_pass_is_ready(fresh):
    led = L.apply_findings(fresh, all_findings(fresh))
    assert status_of(led, SR.GOAL_COMPLETED) == RS.READY


def test_real_ledger_one_major_fail_needs_review(fresh):
    first = next(r for _, r in fresh.results() if r.applicable and catalog.get(r.rule_id).level != C)
    led = L.apply_findings(fresh, all_findings(fresh, lambda s: Outcome.FAIL if s.rule_id == first.rule_id else Outcome.PASS))
    assert status_of(led, SR.GOAL_COMPLETED) == RS.NEEDS_REVIEW


def test_real_ledger_tool_failure_is_blocked(fresh):
    fs = [*all_findings(fresh), F("SYS-001", Outcome.ABSTAIN, C, subject="shipment_check")]
    assert status_of(L.apply_findings(fresh, fs), SR.GOAL_COMPLETED) == RS.BLOCKED


def test_real_ledger_waived_major_is_ready(fresh):
    spec = next(catalog.get(r.rule_id) for _, r in fresh.results() if r.applicable and catalog.get(r.rule_id).waivable
                and catalog.get(r.rule_id).level != C)
    led = L.apply_findings(fresh, all_findings(fresh, lambda s: Outcome.FAIL if s == spec else Outcome.PASS))
    assert status_of(led, SR.GOAL_COMPLETED) == RS.NEEDS_REVIEW
    assert status_of(L.waive(led, spec.rule_id, "WV-1"), SR.GOAL_COMPLETED) == RS.READY


# ---- halted_reason (S2 harness) -> StopReason --------------------------------------------------- #
@pytest.mark.parametrize("halted,expected", [
    (None, None),
    ("budget_steps_exceeded", SR.BUDGET_EXHAUSTED),
    ("budget_tool_calls_exceeded", SR.BUDGET_EXHAUSTED),
    ("budget_tokens_exceeded", SR.BUDGET_EXHAUSTED),
    ("budget_cost_exceeded", SR.BUDGET_EXHAUSTED),
    ("budget_wall_time_exceeded", SR.BUDGET_EXHAUSTED),
    ("circuit_breaker_triggered", SR.NO_PROGRESS),
    ("a_reason_nobody_mapped", SR.SYSTEM_FAILURE),  # fail closed
])
def test_halted_reason_mapping(halted, expected):
    assert stop_reason_from_halt(halted) == expected


def test_stop_reason_has_the_seven_brd_values():
    assert {s.value for s in SR} == {"GOAL_COMPLETED", "WAITING_FOR_EVIDENCE", "WAITING_FOR_HUMAN",
                                     "POLICY_DENIED", "BUDGET_EXHAUSTED", "NO_PROGRESS", "SYSTEM_FAILURE"}


def test_not_assessed_value():
    assert RS.NOT_ASSESSED.value == "not_assessed"


# ---- BUG-07: decide() with no findings must not be READY ---------------------------------------- #
def test_decide_with_no_findings_is_not_assessed(raw):
    d = decide(build(raw), [])
    assert d.status == RS.NOT_ASSESSED
    assert d.status != RS.READY
    assert d.reasons


def test_decide_with_findings_unchanged(raw):
    assert decide(build(raw), [F("X")]).status == RS.READY
