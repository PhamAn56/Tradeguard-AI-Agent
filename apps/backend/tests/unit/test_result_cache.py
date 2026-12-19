"""S4-05 RULE-037: reuse results only when input hash, rule version and policy version are unchanged.

Cached: the findings of the mandatory tools. The Gate and the ledger are recomputed every time.
``policy_version`` comes from the caller until the Policy Profile (S1/S2) defines it; with no
``policy_version`` nothing is cached.
"""

import copy
import json

import pytest

from conftest import pr_lookup
from app.policies import ledger as L
from app.policies.cache import ResultCache, ResultKey, result_key, reuse_ledger
from app.policies.catalog import MANDATORY_TOOLS, Obligation
from app.policies.gate import gate
from app.policies.ledger import ObligationStatus as ST
from app.policies.runner import PolicyGateRunner
from app.repositories.store import RunStore
from app.harness.stop_reasons import StopReason
from app.schemas.transaction import Evidence, Finding, Outcome, ReadinessStatus, Severity
from test_bec_gate import DEV, with_payment_data


@pytest.fixture
def clean():
    case = next(json.loads(l) for l in DEV.read_text().splitlines() if json.loads(l)["scenario"] == "clean")
    return with_payment_data(case["context"])


class Counting:
    """Wraps every mandatory tool with a call counter."""

    def __init__(self):
        from app.policies import runner as R
        self.calls = []
        self.fns = {f"{n}_fn": self._wrap(n, getattr(R, n)) for n in MANDATORY_TOOLS}

    def _wrap(self, name, fn):
        def run(ctx):
            self.calls.append(name)
            return fn(ctx)
        return run


def make(cache, version="p1", counting=None):
    counting = counting or Counting()
    r = PolicyGateRunner(payment_requests=pr_lookup(RunStore()), cache=cache, policy_version=version,
                         **counting.fns)
    return r, counting


# ---- the key -------------------------------------------------------------------------------- #
def test_key_has_the_three_parts():
    k = result_key("h", "c", "p")
    assert k == ResultKey("h", "c", "p")


@pytest.mark.parametrize("args", [("", "c", "p"), ("h", " ", "p"), ("h", "c", None), (None, "c", "p")])
def test_incomplete_key_is_none(args):
    assert result_key(*args) is None


@pytest.mark.parametrize("change", [("h2", "c", "p"), ("h", "c2", "p"), ("h", "c", "p2")])
def test_changing_any_part_changes_the_key(change):
    assert result_key("h", "c", "p") != result_key(*change)


# ---- cache behaviour in the runner ------------------------------------------------------------ #
def test_second_identical_run_uses_the_cache_and_gives_the_same_verdict(clean):
    cache = ResultCache()
    r, c = make(cache)
    first = r.verify(clean)
    n = len(c.calls)
    second = r.verify(clean)
    assert n == len(MANDATORY_TOOLS) and len(c.calls) == n, "no tool ran the second time"
    assert first["raw_result"]["cache"]["hit"] is False and second["raw_result"]["cache"]["hit"] is True
    for k in ("readiness", "decision", "findings", "complete"):
        assert first[k] == second[k]
    assert first["raw_result"]["ledger"] == second["raw_result"]["ledger"]


def test_a_cache_hit_still_runs_the_gate_with_the_new_stop_reason(clean):
    cache = ResultCache()
    r, _ = make(cache)
    assert r.verify(clean)["readiness"] == "READY"
    assert r.verify(clean, stop_reason=StopReason.SYSTEM_FAILURE)["readiness"] == "BLOCKED"


def test_changed_input_is_recomputed(clean):
    cache = ResultCache()
    r, c = make(cache)
    r.verify(clean)
    other = copy.deepcopy(clean)
    other["payment_request"]["amount"] = "1.00"
    res = r.verify(other)
    assert len(c.calls) == 2 * len(MANDATORY_TOOLS) and res["raw_result"]["cache"]["hit"] is False
    assert res["readiness"] == "BLOCKED"


def test_changed_policy_version_is_recomputed(clean):
    cache = ResultCache()
    r1, c = make(cache, "p1")
    r1.verify(clean)
    r2, _ = make(cache, "p2", c)
    res = r2.verify(clean)
    assert len(c.calls) == 2 * len(MANDATORY_TOOLS) and res["raw_result"]["cache"]["hit"] is False


def test_changed_catalog_version_is_recomputed(clean, monkeypatch):
    cache = ResultCache()
    r, c = make(cache)
    r.verify(clean)
    monkeypatch.setattr("app.policies.runner.catalog.CATALOG_VERSION", "v2-next")
    res = r.verify(clean)
    assert len(c.calls) == 2 * len(MANDATORY_TOOLS) and res["raw_result"]["cache"]["hit"] is False


def test_changed_v1_rule_catalog_version_is_recomputed(clean, monkeypatch):
    cache = ResultCache()
    r, c = make(cache)
    r.verify(clean)
    monkeypatch.setattr("app.policies.runner.v1_rules.CATALOG_VERSION", "v1-next")
    assert r.verify(clean)["raw_result"]["cache"]["hit"] is False


def test_without_a_policy_version_nothing_is_cached(clean):
    cache = ResultCache()
    r, c = make(cache, version=None)
    r.verify(clean)
    r.verify(clean)
    assert len(c.calls) == 2 * len(MANDATORY_TOOLS) and len(cache) == 0
    assert r.verify(clean)["raw_result"]["cache"] == {"hit": False, "key": None}


def test_without_a_cache_behaviour_is_unchanged(clean):
    res = PolicyGateRunner(payment_requests=pr_lookup(RunStore())).verify(clean)
    assert res["raw_result"]["cache"] == {"hit": False, "key": None} and res["readiness"] == "READY"


def test_a_run_with_a_failed_tool_is_never_cached(clean):
    cache = ResultCache()
    c = Counting()
    c.fns["amount_check_fn"] = lambda ctx: (_ for _ in ()).throw(RuntimeError("x"))
    r, _ = make(cache, counting=c)
    assert r.verify(clean)["readiness"] == "BLOCKED"
    assert len(cache) == 0


def test_cached_findings_cannot_be_changed_by_a_caller(clean):
    cache = ResultCache()
    r, _ = make(cache)
    r.verify(clean)
    key = next(iter(cache._items))
    got = cache.get(key)
    got.findings.clear()
    assert cache.get(key).findings, "the cache hands out copies"


def test_cache_is_keyed_by_the_snapshot_so_tenants_do_not_share_results(clean):
    cache = ResultCache()
    r, c = make(cache)
    r.verify(clean)
    other = copy.deepcopy(clean)
    other["tenant_id"] = "t-other"
    for doc in ("po", "invoice", "packing_list", "bill_of_lading", "payment_instruction"):
        if other.get(doc):
            other[doc]["tenant_id"] = "t-other"
    res = r.verify(other)
    assert res["raw_result"]["cache"]["hit"] is False


# ---- STALE: a ledger reused under a different key --------------------------------------------- #
def passed_ledger(clean):
    res = PolicyGateRunner(payment_requests=pr_lookup(RunStore())).verify(clean)
    return L.Ledger.model_validate(res["raw_result"]["ledger"])


def test_reuse_under_the_same_key_keeps_the_ledger(clean):
    led = passed_ledger(clean)
    k = result_key("h", "c", "p")
    assert reuse_ledger(led, k, result_key("h", "c", "p")) == led


@pytest.mark.parametrize("current", [("h2", "c", "p"), ("h", "c2", "p"), ("h", "c", "p2")])
def test_reuse_under_another_key_marks_every_result_stale(clean, current):
    led = passed_ledger(clean)
    out = reuse_ledger(led, result_key("h", "c", "p"), result_key(*current))
    assert all(r.status in (ST.STALE, ST.NOT_APPLICABLE) for _, r in out.results())
    assert any(r.status == ST.STALE for _, r in out.results())
    assert all(o.status in (ST.STALE, ST.NOT_APPLICABLE) for o in out.obligations)
    assert out.context_hash == led.context_hash, "the ledger is not re-bound to the new snapshot"


def test_reuse_with_an_unknown_current_key_is_stale(clean):
    out = reuse_ledger(passed_ledger(clean), result_key("h", "c", "p"), None)
    assert any(r.status == ST.STALE for _, r in out.results())


def test_stale_ledger_is_never_ready(clean):
    out = L.mark_stale(passed_ledger(clean), "input changed")
    res = gate(out, StopReason.COMPLETED)
    assert res.status != ReadinessStatus.READY


def test_stale_critical_result_blocks_and_stale_major_needs_review(clean):
    out = L.mark_stale(passed_ledger(clean), "input changed")
    assert gate(out).status == ReadinessStatus.BLOCKED  # catalog has Critical rules, all STALE
    only_major = out.model_copy(deep=True)
    for _, r in only_major.results():
        if r.status == ST.STALE:
            r.level = Severity.MAJOR
    assert gate(only_major).status == ReadinessStatus.NEEDS_REVIEW


def test_stale_voids_a_waiver_and_keeps_the_history():
    from conftest import build  # noqa: F401
    f = Finding(rule_id="DOC-011", rule_version="1", check="t", outcome=Outcome.FAIL, severity=Severity.MAJOR,
                message="x", evidence=[Evidence(doc_id="d1")])
    import make_fixtures
    from app.schemas.transaction import TransactionContext
    ctx = TransactionContext.model_validate(make_fixtures._fix_versions(make_fixtures.clean_case()))
    led = L.waive(L.apply_findings(L.new_ledger(ctx, "h"), [f]), "RULE-004", "WV-1")
    assert led.rule("RULE-004").status == ST.WAIVED
    out = L.mark_stale(led, "snapshot changed")
    r = out.rule("RULE-004")
    assert r.status == ST.STALE and r.waiver_id is None
    assert r.waiver_history and r.waiver_history[-1].waiver_id == "WV-1" and "snapshot changed" in r.waiver_history[-1].ended


def test_pending_and_not_applicable_are_not_made_stale():
    led = L.Ledger(tenant_id="t", transaction_id="x", context_hash="h", obligations=[
        L.ObligationEntry(id=Obligation.PR, status=ST.PENDING, rule_results=[
            L.RuleResult(rule_id="RULE-035", status=ST.PENDING, level=Severity.CRITICAL),
            L.RuleResult(rule_id="RULE-X", status=ST.NOT_APPLICABLE, applicable=False)])])
    out = L.mark_stale(led, "r")
    assert [r.status for _, r in out.results()] == [ST.PENDING, ST.NOT_APPLICABLE]


def test_mark_stale_does_not_change_its_input(clean):
    led = passed_ledger(clean)
    before = led.model_dump_json()
    L.mark_stale(led, "r")
    assert led.model_dump_json() == before
