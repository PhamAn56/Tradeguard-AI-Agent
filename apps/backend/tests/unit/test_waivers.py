"""Waivers by canonical Rule ID and finding scope (policies.ledger + policies.waivers, S2 bridge).

A waiver confirms one finding (rule + subject). The rule is WAIVED only when every open subject of it
has an active waiver; a waiver the ledger cannot accept changes nothing and the result stays open.
"""

import pytest

from conftest import build
from app.core.config import load_approval_policy
from app.harness.stop_reasons import StopReason
from app.policies import catalog, ledger as L
from app.policies.catalog import Obligation
from app.policies.gate import gate
from app.policies.ledger import ObligationStatus as ST, WaiverNotAllowedError
from app.policies.waivers import apply_waivers, canonical_rule_id, regate, waiver_refs
from app.schemas.transaction import Outcome, ReadinessStatus as RS, Severity
from test_policy_gate import F, all_findings

HASH = "sha256-test-context"
V1, CANON = "DOC-011", "RULE-004"  # a waivable rule (closure W) at Major


@pytest.fixture
def fresh(raw):
    return L.new_ledger(build(raw), HASH)


def with_open(fresh, subjects, outcome=Outcome.FAIL, rule=V1):
    """A real ledger where every rule passes except ``rule``, which is open for each of ``subjects``."""
    findings = [f for f in all_findings(fresh) if f.rule_id != rule]
    findings += [F(rule, outcome, subject=s) for s in subjects]
    return L.apply_findings(fresh, findings)


def res(led, rule=CANON):
    return led.rule(rule)


def row(subject, rule=V1, **over):
    """What S2's store.list_waivers returns for one waiver."""
    base = {"run_id": "run-1", "seq": 1, "finding_key": f"{rule}|{subject}", "rule_id": rule,
            "context_hash": HASH, "role": "finance_manager"}
    return {**base, **over}


# ---- the ledger knows which subjects are open ------------------------------------------------- #
def test_open_subjects_are_recorded_and_reset(fresh):
    led = with_open(fresh, ["INV-L1", "INV-L2"])
    assert res(led).open_subjects == ["INV-L1", "INV-L2"] and res(led).status == ST.FAILED
    again = L.apply_findings(led, [f for f in all_findings(fresh) if f.rule_id != V1] + [F(V1, Outcome.FAIL, subject="INV-L2")])
    assert res(again).open_subjects == ["INV-L2"]


def test_a_finding_without_subject_is_the_empty_subject(fresh):
    assert res(with_open(fresh, [None])).open_subjects == [""]


# ---- one subject never waives the rule --------------------------------------------------------- #
def test_waiving_one_of_two_subjects_leaves_the_rule_open(fresh):
    led = L.waive(with_open(fresh, ["A", "B"]), CANON, "WV-1", subject="A")
    r = res(led)
    assert r.status == ST.FAILED and r.waiver_id is None and r.subject_waivers == {"A": "WV-1"}
    assert gate(led, StopReason.COMPLETED).status == RS.NEEDS_REVIEW


def test_waiving_every_open_subject_waives_the_rule(fresh):
    led = L.waive(L.waive(with_open(fresh, ["A", "B"]), CANON, "WV-1", subject="A"), CANON, "WV-2", subject="B")
    r = res(led)
    assert r.status == ST.WAIVED and r.waived_status == ST.FAILED and r.waiver_id == "WV-1;WV-2"
    assert gate(led, StopReason.COMPLETED).status == RS.READY


def test_v1_code_and_canonical_id_are_the_same_rule(fresh):
    a = L.waive(with_open(fresh, ["A"]), V1, "WV-1", subject="A")
    b = L.waive(with_open(fresh, ["A"]), CANON, "WV-1", subject="A")
    assert res(a).model_dump() == res(b).model_dump() and res(a).status == ST.WAIVED


def test_a_subject_that_is_not_open_cannot_be_waived(fresh):
    with pytest.raises(WaiverNotAllowedError, match="not an open subject"):
        L.waive(with_open(fresh, ["A"]), CANON, "WV-1", subject="Z")


def test_the_same_subject_cannot_be_waived_twice(fresh):
    led = L.waive(with_open(fresh, ["A", "B"]), CANON, "WV-1", subject="A")
    with pytest.raises(WaiverNotAllowedError, match="already has an active waiver"):
        L.waive(led, CANON, "WV-2", subject="A")


def test_whole_rule_and_per_subject_waivers_do_not_mix(fresh):
    base = with_open(fresh, ["A", "B"])
    with pytest.raises(WaiverNotAllowedError, match="already waived as a whole"):
        L.waive(L.waive(base, CANON, "WV-1"), CANON, "WV-2", subject="A")
    with pytest.raises(WaiverNotAllowedError, match="per-subject waivers"):
        L.waive(L.waive(base, CANON, "WV-1", subject="A"), CANON, "WV-2")


def test_the_explicit_whole_rule_waiver_still_covers_every_open_subject(fresh):
    led = L.waive(with_open(fresh, ["A", "B"]), CANON, "WV-9")
    assert res(led).status == ST.WAIVED and res(led).waiver_id == "WV-9"


def test_critical_and_non_waivable_rules_are_refused(fresh):
    crit = L.apply_findings(fresh, [f for f in all_findings(fresh) if f.rule_id != V1]
                            + [F(V1, Outcome.FAIL, Severity.CRITICAL, subject="A")])
    with pytest.raises(WaiverNotAllowedError, match="Critical"):
        L.waive(crit, CANON, "WV-1", subject="A")
    not_waivable = next(r.rule_id for r in catalog.RULES.values() if not r.waivable and r.kind == catalog.RuleKind.CHECK)
    with pytest.raises(WaiverNotAllowedError, match="cannot be waived"):
        L.waive(fresh, not_waivable, "WV-1", subject="A")


@pytest.mark.parametrize("bad", ["", "  ", None, 3])
def test_a_waiver_needs_an_id(fresh, bad):
    with pytest.raises(WaiverNotAllowedError):
        L.waive(with_open(fresh, ["A"]), CANON, bad, subject="A")


# ---- re-evaluation, snapshot change and revocation ---------------------------------------------- #
def waived_ab(fresh):
    led = with_open(fresh, ["A", "B"])
    return L.waive(L.waive(led, CANON, "WV-1", subject="A"), CANON, "WV-2", subject="B")


def test_same_findings_keep_the_waivers(fresh):
    led = waived_ab(fresh)
    findings = [f for f in all_findings(fresh) if f.rule_id != V1] + [F(V1, Outcome.FAIL, subject=s) for s in ("A", "B")]
    assert res(L.apply_findings(led, findings)).status == ST.WAIVED


def test_a_new_open_subject_is_not_covered_by_the_old_waivers(fresh):
    led = waived_ab(fresh)
    findings = [f for f in all_findings(fresh) if f.rule_id != V1] + [F(V1, Outcome.FAIL, subject=s) for s in ("A", "C")]
    r = res(L.apply_findings(led, findings))
    assert r.status == ST.FAILED and r.subject_waivers == {"A": "WV-1"}  # B is gone (history), C is uncovered
    assert [h.waiver_id for h in r.waiver_history] == ["WV-2"]


def test_a_fixed_rule_ends_its_waivers(fresh):
    led = waived_ab(fresh)
    r = res(L.apply_findings(led, all_findings(fresh)))
    assert r.status == ST.PASSED and r.subject_waivers == {} and r.waiver_id is None
    assert {h.waiver_id for h in r.waiver_history} == {"WV-1", "WV-2"}


def test_a_stale_snapshot_ends_every_subject_waiver_even_partial_ones(fresh):
    partial = L.waive(with_open(fresh, ["A", "B"]), CANON, "WV-1", subject="A")
    for led in (partial, waived_ab(fresh)):
        r = res(L.mark_stale(led, "documents changed"))
        assert r.status == ST.STALE and r.subject_waivers == {} and r.waiver_id is None
        assert r.waiver_history


def test_revoking_one_subject_reopens_the_rule(fresh):
    led = L.revoke_waiver(waived_ab(fresh), V1, "role changed", subject="B")
    r = res(led)
    assert r.status == ST.FAILED and r.subject_waivers == {"A": "WV-1"} and r.waiver_id is None
    assert gate(led, StopReason.COMPLETED).status == RS.NEEDS_REVIEW


def test_revoking_without_a_subject_ends_them_all(fresh):
    r = res(L.revoke_waiver(waived_ab(fresh), CANON, "expired"))
    assert r.status == ST.FAILED and r.subject_waivers == {}
    with pytest.raises(WaiverNotAllowedError):
        L.revoke_waiver(with_open(fresh, ["A"]), CANON, "x", subject="A")


# ---- S2 rows -> ledger -------------------------------------------------------------------------- #
def test_canonical_rule_id_accepts_both_spellings_and_nothing_else():
    assert canonical_rule_id("DOC-011") == canonical_rule_id("RULE-004") == "RULE-004"
    assert canonical_rule_id("NOPE-1") is None and canonical_rule_id(None) is None and canonical_rule_id(4) is None


def test_s2_waiver_rows_waive_the_subject_in_their_finding_key(fresh):
    led, rejected = apply_waivers(with_open(fresh, ["A", "B"]), [row("A", seq=1)])
    assert rejected == [] and res(led).subject_waivers == {"A": "run-1:1"} and res(led).status == ST.FAILED


def test_s2_rows_for_every_open_subject_reach_ready_through_the_gate(fresh):
    led, gated, rejected = regate(with_open(fresh, ["A", "B"]), [row("A", seq=1), row("B", seq=2)], StopReason.COMPLETED)
    assert rejected == [] and gated.status == RS.READY and res(led).waiver_id == "run-1:1;run-1:2"


def test_one_confirmed_subject_is_never_ready(fresh):
    _, gated, rejected = regate(with_open(fresh, ["A", "B"]), [row("A")], StopReason.COMPLETED)
    assert rejected == [] and gated.status == RS.NEEDS_REVIEW


def test_regate_takes_the_ledger_dict_the_runner_returns(fresh):
    raw_ledger = with_open(fresh, ["A"]).model_dump(mode="json")
    _, gated, _ = regate(raw_ledger, [row("A")], StopReason.COMPLETED)
    assert gated.status == RS.READY


@pytest.mark.parametrize("bad,why", [
    (row("A", context_hash="another-snapshot"), "another snapshot"),
    (row("A", rule_id="DOC-001"), "disagree"),
    (row("A", rule_id="NOPE-1", finding_key="NOPE-1|A"), "unknown rule"),
    ({**row("A"), "finding_key": "no-separator"}, "usable finding_key"),
    ({**row("A"), "finding_key": None}, "usable finding_key"),
    ({k: v for k, v in row("A").items() if k != "seq"}, "no id"),
    (row("Z"), "not an open subject"),
    (row("A", rule_id="RULE-001", finding_key="RULE-001|A"), "cannot be waived"),
])
def test_a_waiver_the_ledger_cannot_accept_is_rejected_and_changes_nothing(fresh, bad, why):
    base = with_open(fresh, ["A"])
    led, gated, rejected = regate(base, [bad], StopReason.COMPLETED)
    assert any(why in r for r in rejected), rejected
    assert led.model_dump() == base.model_dump() and gated.status == RS.NEEDS_REVIEW


def test_waiver_refs_keep_an_explicit_waiver_id():
    refs, rejected = waiver_refs([row("A", waiver_id="W-77")], context_hash=HASH)
    assert rejected == [] and refs[0].waiver_id == "W-77" and refs[0].rule_id == CANON and refs[0].subject == "A"


# ---- S2 policy and S4 catalog agree ------------------------------------------------------------- #
def test_every_rule_s2_lets_a_human_waive_is_waivable_in_the_s4_catalog():
    for code in load_approval_policy().waiver.waivable_rule_ids:
        canon = canonical_rule_id(code)
        assert canon is not None, f"{code} is not a catalog rule"
        spec = catalog.RULES[canon]
        assert spec.waivable, f"{code} ({canon}) is waivable for S2 but its closure has no W"
        assert spec.level != Severity.CRITICAL, f"{code} ({canon}) is Critical"
