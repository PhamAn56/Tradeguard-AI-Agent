"""Run the Policy Gate on a stored run and record the verdict where Agent, API and Review read it.

``evaluate_run`` is the one call that turns a Payment Request run (created by the S1 upload flow: V1 checks
done, ``_payment_request`` and ``_server_context`` in the payload, V2 readiness NOT_ASSESSED) into a run with
a real verdict:

1. fill the server-side parts of the context (Payment Request, Payment History) through the S4 adapter;
2. run the mandatory checks and the Gate (``PolicyGateVerificationRunner``: evidence guards, fail closed);
3. optionally apply the S2 waivers that still hold, by canonical Rule ID and subject, and gate again;
4. record the result (``readiness.record_gate_result``) and save the run.

It never approves anything: READY only means a human may now approve, bound to this snapshot (invariant 9).
If anything raises, the run is left as it was, i.e. NOT_ASSESSED for readiness; it is never promoted.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.policies.harness_adapter import (
    PolicyGateVerificationRunner,
    to_verification_result,
)
from app.policies.payment_context import (
    PaymentContextError,
    StorePaymentLookups,
    with_payment_context,
)
from app.policies.readiness import record_gate_result
from app.policies.runner import PolicyGateRunner
from app.policies.waivers import regate
from app.schemas.stop_reasons import StopReason
from app.schemas.transaction import ReadinessStatus, TransactionContext

_DECISION = {s.name: s.value for s in ReadinessStatus}


def _apply_waivers(result: dict[str, Any], waivers: Iterable[Mapping[str, Any]],
                   stop_reason: StopReason | str | None) -> dict[str, Any]:
    ledger = (result.get("raw_result") or {}).get("ledger")
    if not isinstance(ledger, dict) or not result.get("complete"):
        return result  # nothing to waive on an unfinished or failed run
    waived, verdict, rejected = regate(ledger, waivers, stop_reason)
    raw = {**result["raw_result"], "ledger": waived.model_dump(mode="json"), "gate": verdict.model_dump(mode="json"),
           "waivers_rejected": rejected}
    return {**result, "readiness": verdict.status.name, "decision": _DECISION[verdict.status.name], "raw_result": raw}


def evaluate_run(store: Any, run_id: str, tenant_id: str, *, runner: PolicyGateRunner | None = None,
                 waivers: Iterable[Mapping[str, Any]] | None = None,
                 stop_reason: StopReason | str | None = None,
                 halted_reason: str | None = None) -> dict[str, Any]:
    """Verify the run with the Policy Gate and save the recorded verdict; returns the new state."""
    state = store.load(run_id, tenant_id)
    if state is None:
        raise KeyError(run_id)
    payload = state.get("payload")
    lookups = StorePaymentLookups(store)
    gate_runner = runner if runner is not None else PolicyGateRunner(payment_requests=lookups.payment_requests)

    verify_payload = payload
    if isinstance(payload, dict) and payload:
        try:
            ctx = TransactionContext.model_validate(payload)
            ctx = with_payment_context(ctx, payload.get("_payment_request"), lookups)
            verify_payload = ctx.model_dump(mode="json")
        except PaymentContextError:
            raise
        except Exception:  # noqa: BLE001 - an invalid payload is reported by the runner itself (NOT_ASSESSED)
            verify_payload = payload
    harness_runner = PolicyGateVerificationRunner(gate_runner)
    ver = harness_runner.verify(verify_payload, stop_reason=stop_reason, halted_reason=halted_reason)
    result: dict[str, Any] = {k: getattr(ver, k) for k in
                              ("readiness", "decision", "findings", "engine_used", "complete", "raw_result")}
    if waivers is not None:
        result = _apply_waivers(result, waivers, stop_reason)
    recorded = record_gate_result(state, to_verification_result(result))
    store.save(recorded)
    store.add_step(run_id, "policy_gate", result["complete"],
                   detail=f"{result['readiness']} (complete={result['complete']}) by {result['engine_used']}")
    return recorded
