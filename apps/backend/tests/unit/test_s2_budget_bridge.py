from app.harness.budget import BudgetCounter, Limits
from app.harness.dispatch import harnessed_dispatch
from app.harness.orchestrator import AgentHarness
from app.tools.registry.registry import ToolRegistry, ToolSpec


def test_retry_and_scope_share_session_budget():
    registry = ToolRegistry()
    calls = []

    def read(ctx):
        calls.append(ctx)
        if len(calls) == 1:
            raise RuntimeError("transient")
        return {"ok": True}

    registry.register(ToolSpec("read_ledger", "read", {"type":"object","properties":{}}, "read", read, True))
    harness = AgentHarness()
    session = harness.start_session(run_id="run", tenant_id="tenant")
    budget = BudgetCounter(Limits(max_tokens_in=10))
    dispatch = harnessed_dispatch(harness,session,registry,registry.names(),None,budget)
    budget.charge(3,2)
    assert dispatch("read_ledger",{}).ok
    assert session.budget.tool_calls == len(calls) == 2
    assert session.budget.steps == budget.steps == 1
    assert session.budget.tokens == 5
    assert dispatch("read_ledger",{"tenant_id":"different"}).denied
    assert any(e["reason_code"] == "scope_denied" for e in session.audit.events)
    budget.charge(7)
    assert not dispatch("read_ledger",{}).ok
    assert budget.exceeded() and len(calls) == 2
