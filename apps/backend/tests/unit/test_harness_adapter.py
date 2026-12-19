"""S4 Policy Gate behind the S2 Harness contract (app.policies.harness_adapter).

The Gate returns a dict, the Harness wants a ``VerificationResult`` from a ``VerificationRunner``.
These tests pin the adapter, and run the real ``AgentHarness`` with the Gate as its runner.
"""

from __future__ import annotations

import copy

import pytest

from conftest import build
from app.harness import AgentHarness, VerificationResult, VerificationRunner
from app.harness.stop_reasons import ABNORMAL, StopReason
from app.policies.harness_adapter import PolicyGateVerificationRunner, to_verification_result
from app.policies.payment_context import StorePaymentLookups, with_payment_context
from app.policies.runner import PolicyGateRunner
from app.repositories.store import RunStore
from test_payment_context import AT, canon_pr, seeded_store

T = "t-harbourline"


def ready_payload(raw):
    """A payload whose Payment Request and history make the Gate say READY (server-side data filled)."""
    store = seeded_store()
    lookups = StorePaymentLookups(store)
    ctx = with_payment_context(build(copy.deepcopy(raw)), canon_pr(), lookups)
    return ctx.model_dump(mode="json"), lookups


def gate_runner(lookups):
    return PolicyGateVerificationRunner(PolicyGateRunner(payment_requests=lookups.payment_requests))


# ---- the protocol ------------------------------------------------------------------------------ #
def test_adapter_satisfies_the_harness_verification_runner_protocol():
    assert isinstance(PolicyGateVerificationRunner(), VerificationRunner)


def test_result_is_a_verification_result_with_the_gate_values(raw):
    payload, lookups = ready_payload(raw)
    res = gate_runner(lookups).verify(payload)
    plain = PolicyGateRunner(payment_requests=lookups.payment_requests).verify(payload)
    assert isinstance(res, VerificationResult)
    assert (res.readiness, res.decision, res.engine_used, res.complete) == (
        plain["readiness"], plain["decision"], plain["engine_used"], plain["complete"])
    assert res.findings == plain["findings"] and res.raw_result == plain["raw_result"]
    assert res.readiness == "READY" and res.complete is True


def test_stop_reasons_reach_the_gate(raw):
    payload, lookups = ready_payload(raw)
    assert gate_runner(lookups).verify(payload, stop_reason=StopReason.SYSTEM_FAILURE).readiness == "BLOCKED"
    assert gate_runner(lookups).verify(payload, halted_reason="never_heard_of_it").readiness == "BLOCKED"


# ---- evidence guards (same as the V1 adapter, invariants 10-11) --------------------------------- #
@pytest.mark.parametrize("payload", [None, {}, [], "text"])
def test_missing_payload_is_not_assessed(payload):
    res = PolicyGateVerificationRunner().verify(payload)
    assert res.readiness == "NOT_ASSESSED" and res.complete is False


def test_no_evidence_is_not_assessed(raw):
    payload, lookups = ready_payload(raw)
    res = gate_runner(lookups).verify(payload, evidence_sources=[])
    assert res.readiness == "NOT_ASSESSED" and res.complete is False


@pytest.mark.parametrize("sources", [[{"source_type": "experience_memory", "id": "m-1"}], ["experience_memory"]])
def test_memory_as_evidence_is_blocked_before_the_gate_runs(raw, sources):
    payload, lookups = ready_payload(raw)
    res = gate_runner(lookups).verify(payload, evidence_sources=sources)
    assert res.readiness == "BLOCKED" and res.complete is False
    assert res.findings[0]["reason_code"] == "memory_as_evidence_forbidden"


def test_memory_evidence_embedded_in_the_payload_is_blocked(raw):
    payload, lookups = ready_payload(raw)
    for extra in ({"source_type": "experience_memory"}, {"evidence_sources": [{"source_type": "experience_memory"}]}):
        res = gate_runner(lookups).verify({**payload, **extra})
        assert res.readiness == "BLOCKED", extra


def test_current_evidence_is_accepted(raw):
    payload, lookups = ready_payload(raw)
    res = gate_runner(lookups).verify(payload, evidence_sources=[{"source_type": "invoice", "id": "doc-1"}])
    assert res.readiness == "READY"


# ---- never repaired into something more permissive ---------------------------------------------- #
GOOD = {"readiness": "READY", "decision": "ready_for_approval", "findings": [], "engine_used": "policy_gate_v1",
        "complete": True, "raw_result": None}


@pytest.mark.parametrize("bad", [
    None, {}, "READY", {k: v for k, v in GOOD.items() if k != "complete"},
    {**GOOD, "readiness": "APPROVED"}, {**GOOD, "readiness": "ready"},
])
def test_a_malformed_gate_result_is_blocked(bad):
    out = to_verification_result(bad)
    assert out.readiness == "BLOCKED" and out.complete is False


@pytest.mark.parametrize("readiness", ["READY", "NEEDS_REVIEW"])
def test_an_incomplete_result_cannot_be_ready_or_needs_review(readiness):
    out = to_verification_result({**GOOD, "readiness": readiness, "complete": False})
    assert out.readiness == "BLOCKED"


@pytest.mark.parametrize("readiness", ["BLOCKED", "NOT_ASSESSED"])
def test_an_incomplete_blocked_or_not_assessed_result_is_kept(readiness):
    out = to_verification_result({**GOOD, "readiness": readiness, "decision": readiness.lower(), "complete": False})
    assert out.readiness == readiness


# ---- the real Harness with the Gate as its runner ---------------------------------------------- #
def test_harness_runs_the_gate_as_its_mandatory_verification(raw):
    payload, lookups = ready_payload(raw)
    harness = AgentHarness(verification_runner=gate_runner(lookups))
    session = harness.start_session(run_id="run-gate")
    assert session.readiness == "NOT_ASSESSED"
    res = harness.run_mandatory_verification(session, payload)
    assert res.readiness == "READY" and res.engine_used == "policy_gate_v1" and res.complete is True
    assert session.readiness == "READY"


def test_harness_with_the_gate_never_returns_ready_without_payment_data(raw):
    harness = AgentHarness(verification_runner=PolicyGateVerificationRunner())
    session = harness.start_session(run_id="run-nodata")
    res = harness.run_mandatory_verification(session, copy.deepcopy(raw))  # no Payment Request, no history
    assert res.readiness != "READY" and session.readiness != "READY"


def test_harness_turns_a_crashing_gate_into_blocked(raw):
    class Crashing(PolicyGateVerificationRunner):
        def verify(self, payload, **kw):
            raise RuntimeError("boom")

    harness = AgentHarness(verification_runner=Crashing())
    session = harness.start_session(run_id="run-crash")
    res = harness.run_mandatory_verification(session, copy.deepcopy(raw))
    assert res.readiness in ("BLOCKED", "NOT_ASSESSED") and res.complete is False


@pytest.mark.parametrize("stop", sorted(ABNORMAL, key=lambda s: s.value))
def test_harness_stop_reasons_never_turn_an_unfinished_check_into_ready(raw, stop):
    """The no-data case stays unassessed under every abnormal stop, through the adapter."""
    res = PolicyGateVerificationRunner().verify(copy.deepcopy(raw), stop_reason=stop)
    assert res.readiness != "READY"
