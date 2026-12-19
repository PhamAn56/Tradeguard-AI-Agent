"""S4-05: the check tools are mandatory and run by the runner, never chosen by an Agent.

AC-MVP-001 (clean files READY) and the mapping of document / shipment findings into OBL-BASE,
OBL-COM and OBL-SHP are checked on the v1 dev set. The test that the Agent's own tool allowlist
excludes these tools needs the V2 registry (S3) / harness (S2) and is not here yet.
"""

import json

import pytest

from conftest import pr_lookup
from app.engines.matching.document_check import document_check
from app.engines.verification.shipment_check import shipment_check
from app.policies import catalog
from app.policies.catalog import MANDATORY_TOOLS, Obligation
from app.policies.runner import PolicyGateRunner
from app.repositories.store import RunStore
from app.schemas.transaction import TransactionContext
from test_bec_gate import DEV, with_payment_data


def dev_cases():
    return [json.loads(l) for l in DEV.read_text().splitlines()]


@pytest.fixture
def clean():
    return with_payment_data(next(c["context"] for c in dev_cases() if c["scenario"] == "clean"))


def runner(**kw):
    return PolicyGateRunner(payment_requests=pr_lookup(RunStore()), **kw)


# ---- the list of mandatory tools is policy, not a choice --------------------------------------- #
def test_mandatory_tools_are_a_fixed_tuple_in_policy():
    assert isinstance(MANDATORY_TOOLS, tuple)
    assert {"document_check", "shipment_check", "payment_check", "amount_check", "beneficiary_check"} == set(MANDATORY_TOOLS)
    assert set(MANDATORY_TOOLS) == set(catalog.TOOL_OBLIGATIONS), "every mandatory tool says which obligations it feeds"


def test_runner_runs_exactly_the_mandatory_tools():
    assert [name for name, _ in PolicyGateRunner()._checks] == list(MANDATORY_TOOLS)


def test_every_mandatory_tool_runs_once_per_verify(clean):
    calls = []

    def spy(name):
        return lambda ctx: calls.append(name) or []

    runner(document_check_fn=spy("document_check"), shipment_check_fn=spy("shipment_check"),
           payment_check_fn=spy("payment_check"), amount_check_fn=spy("amount_check"),
           beneficiary_check_fn=spy("beneficiary_check")).verify(clean)
    assert sorted(calls) == sorted(MANDATORY_TOOLS)


def test_tools_still_run_after_another_tool_failed(clean):
    calls = []

    def boom(ctx):
        raise RuntimeError("x")

    spy = lambda name: (lambda ctx: calls.append(name) or [])  # noqa: E731
    runner(document_check_fn=boom, shipment_check_fn=spy("shipment_check"), payment_check_fn=spy("payment_check"),
           amount_check_fn=spy("amount_check"), beneficiary_check_fn=spy("beneficiary_check")).verify(clean)
    assert sorted(calls) == sorted(set(MANDATORY_TOOLS) - {"document_check"})


@pytest.mark.parametrize("kw", [{"stop_reason": "BUDGET_EXHAUSTED"}, {"halted_reason": "circuit_breaker_triggered"},
                                {"stop_reason": "POLICY_DENIED"}])
def test_a_stop_reason_does_not_skip_a_tool(clean, kw):
    calls = []
    spy = lambda name: (lambda ctx: calls.append(name) or [])  # noqa: E731
    runner(**{f"{n}_fn": spy(n) for n in MANDATORY_TOOLS}).verify(clean, **kw)
    assert sorted(calls) == sorted(MANDATORY_TOOLS)


def test_passing_none_does_not_drop_a_tool():
    r = PolicyGateRunner(document_check_fn=None, shipment_check_fn=None)
    assert dict(r._checks)["document_check"] is document_check
    assert dict(r._checks)["shipment_check"] is shipment_check


@pytest.mark.parametrize("silent", ["document_check", "shipment_check"])
def test_a_silent_document_or_shipment_tool_never_gives_ready(clean, silent):
    res = runner(**{f"{silent}_fn": lambda ctx: []}).verify(clean)
    assert res["readiness"] != "READY"
    pending = {o["id"] for o in res["raw_result"]["ledger"]["obligations"] if o["status"] == "PENDING"}
    expected = {"document_check": {"OBL-BASE", "OBL-COM"}, "shipment_check": {"OBL-SHP"}}[silent]
    assert expected <= pending


# ---- findings land in the right obligation (AC-MVP-001 / 002) ----------------------------------- #
OBL_OF_TOOL = {"document_check": {Obligation.BASE, Obligation.COM}, "shipment_check": {Obligation.SHP}}


@pytest.mark.parametrize("tool,fn", [("document_check", document_check), ("shipment_check", shipment_check)])
def test_every_finding_of_the_tool_maps_into_its_obligations(tool, fn):
    seen = set()
    for case in dev_cases():
        for f in fn(TransactionContext.model_validate(case["context"])):
            rid = catalog.V1_TO_RULE.get(f.rule_id)
            assert rid is not None, f"{f.rule_id} from {tool} has no RULE-xxx in V1_TO_RULE"
            assert catalog.get(rid).obligation in OBL_OF_TOOL[tool], (f.rule_id, rid)
            seen.add(rid)
    assert seen, "tool produced no findings on the dev set"


def test_clean_files_are_ready_and_bound_to_the_snapshot():
    """AC-MVP-001 (on the dev set, with the V2 inputs added)."""
    res = None
    for case in (c for c in dev_cases() if c["scenario"] in ("clean", "verified_change", "swift_11_char_equivalent")):
        ctx = with_payment_data(case["context"])
        res = runner().verify(ctx)
        assert res["readiness"] == "READY", (case["case_id"], res["raw_result"]["gate"]["reasons"])
        assert res["raw_result"]["ledger"]["context_hash"]
    assert res is not None


def test_obl_base_com_shp_are_all_passed_on_a_clean_file(clean):
    res = runner().verify(clean)
    st = {o["id"]: o["status"] for o in res["raw_result"]["ledger"]["obligations"]}
    assert {st[o.value] for o in (Obligation.BASE, Obligation.COM, Obligation.SHP)} == {"PASSED"}
