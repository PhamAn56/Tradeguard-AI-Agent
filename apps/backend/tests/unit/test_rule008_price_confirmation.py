"""S4-C: does an email confirmation of a price change close RULE-008 (unit price matches the effective price)?

Status: the business decision is OPEN (Finance Controller / Merchandising, see docs/architecture/s4-policy-gate-handoff.md).
Until it is made the fail-closed default applies, and these tests pin it down:

* an email price confirmation is a proposal that waits for a person with authority; it changes no rule result;
* the original PO (price, approval flag) is never rewritten: a confirmation is stored beside it;
* RULE-008 closes only by fixing the data (catalog closure "S"): a new, approved PO revision that carries the price;
* a confirmation whose evidence is no longer valid (snapshot or PO revision changed, revoked, email does not say it)
  is refused and leaves the result exactly as it was without it.
"""

import copy

import pytest

from app.domain.confirmed_facts import ConfirmedFactError, HumanConfirmedFact, attach_confirmed_facts_to_context
from app.policies import catalog
from app.policies import ledger as L
from app.policies.ledger_view import FIX, allowed_actions, ledger_from_state
from app.policies.sample_runs import load_case, v2_run
from app.tools.registry.case_tools import CaseWorkspace, propose_fact

SKU, OLD_PRICE, NEW_PRICE = "PL-220", "5.75", "5.95"
EMAIL = {"email_id": "e2-2", "from": "merch.lee@harbourline.hk",
         "subject": "RE: PO-HL-2026-118 PL-220 fabric cost increase",
         "body": "Hi, approved on our side: PL-220 at USD 5.95/pc for this order only. "
                 "I will issue the PO revision next week."}
SNAPSHOT = "snapshot-A-0123456789"


def price_rule(state):
    """RULE-008 as the Gate holds it: (status, level, open subjects)."""
    r = ledger_from_state(state).rule("RULE-008")
    return r.status.value, r.level.value if r.level else None, tuple(r.open_subjects)


def rule_table(state):
    return {rid: (r.status.value, r.level.value if r.level else None, tuple(r.open_subjects))
            for _o, r in ledger_from_state(state).results() for rid in [r.rule_id]}


def fact(payload, **over):
    po = payload["po"]
    base = dict(fact_id="FACT-1", tenant_id=payload["tenant_id"], transaction_id="TX-S4C", field="unit_price",
                subject=SKU, proposed_value=NEW_PRICE, previous_value=OLD_PRICE, source_ref="email:e2-2",
                confirmed_by="controller@harbourline.hk", confirmed_role="controller", snapshot_hash=SNAPSHOT,
                doc_id=po["doc_id"], doc_revision=po["version"])
    return HumanConfirmedFact(**{**base, **over})


def attach(payload, facts, *, snapshot=SNAPSHOT, revision=None):
    return attach_confirmed_facts_to_context(
        {**payload, "transaction_id": "TX-S4C"}, facts, tenant_id=payload["tenant_id"], transaction_id="TX-S4C",
        current_snapshot_hash=snapshot,
        expected_doc_revisions={payload["po"]["doc_id"]: revision or payload["po"]["version"]},
        known_subjects={ln["sku"] for ln in payload["po"]["lines"]},
        known_evidence_refs={"email:e2-2"}, evidence_contents={"email:e2-2": EMAIL["body"]})


@pytest.fixture(scope="module")
def mismatch():
    payload = load_case("case2")
    state, _ = v2_run(payload, transaction_id="TX-S4C")
    return payload, state


# ---- the decision that is still open: fail closed ----------------------------------------------- #
def test_the_mismatch_is_what_we_think_it_is(mismatch):
    payload, state = mismatch
    po_line = next(l for l in payload["po"]["lines"] if l["sku"] == SKU)
    inv_line = next(l for l in payload["invoice"]["lines"] if l["sku"] == SKU)
    assert (po_line["unit_price"]["value"], inv_line["unit_price"]["value"]) == (OLD_PRICE, NEW_PRICE)
    assert price_rule(state) == ("FAILED", "major", ("inv line 2 (PL-220)",))


def test_catalog_lets_rule_008_close_only_by_fixing_the_data():
    spec = catalog.get("RULE-008")
    assert spec.closure == frozenset({catalog.Closure.FIX}) and not spec.waivable
    assert "RULE-008" not in catalog.WAIVABLE_RULES


def test_a_valid_email_confirmation_changes_no_rule_result(mismatch):
    payload, before = mismatch
    enriched = attach(payload, [fact(payload)])
    assert len(enriched["_confirmed_supporting_facts"]) == 1
    after, _ = v2_run(enriched, transaction_id="TX-S4C")
    assert price_rule(after) == price_rule(before) == ("FAILED", "major", ("inv line 2 (PL-220)",))
    assert rule_table(after) == rule_table(before)  # not one rule moved
    assert after["policy_gate"]["readiness"] == before["policy_gate"]["readiness"] != "READY"


def test_the_original_po_is_kept_as_it_was(mismatch):
    payload, _ = mismatch
    original = copy.deepcopy(payload)
    enriched = attach(payload, [fact(payload)])
    assert payload == original  # the input was not touched
    for key in ("po", "invoice", "payment_instruction", "verified_beneficiary"):
        assert enriched[key] == original[key]
    po_line = next(l for l in enriched["po"]["lines"] if l["sku"] == SKU)
    assert po_line["unit_price"]["value"] == OLD_PRICE and enriched["po"]["approved"] is True
    assert enriched["_confirmed_supporting_facts"][0]["fact_layer"] == "human_confirmed_supporting"


def test_no_closure_route_exists_for_rule_008_in_the_ledger(mismatch):
    _, state = mismatch
    led = ledger_from_state(state)
    assert allowed_actions(led.rule("RULE-008")) == [FIX]
    with pytest.raises(L.WaiverNotAllowedError):
        L.waive(led, "RULE-008", "W-1")
    with pytest.raises(L.WaiverNotAllowedError):
        L.waive(led, "DOC-023", "W-1", subject="inv line 2 (PL-220)")


def test_the_agent_can_only_propose_the_price_and_it_waits_for_a_person(mismatch):
    payload, state = mismatch
    ws = CaseWorkspace(state=state, emails=[EMAIL])
    out = propose_fact(ws, "unit_price", NEW_PRICE, "email:e2-2", "the email says 5.95", subject=SKU,
                       doc_id=payload["po"]["doc_id"], doc_revision=payload["po"]["version"])
    assert out["status"] == "pending_human_confirmation" and "does not change any rule result" in out["note"]
    assert ws.facts[0]["status"] == "pending_human_confirmation"
    assert price_rule(state) == ("FAILED", "major", ("inv line 2 (PL-220)",))  # the run is exactly as before


# ---- retry with a new PO ------------------------------------------------------------------------- #
def new_po_revision(payload, *, price=NEW_PRICE, approved=True, version=3):
    q = copy.deepcopy(payload)
    po = q["po"]
    po["version"], po["approved"] = version, approved
    for line in po["lines"]:
        if line["sku"] == SKU:
            line["unit_price"]["value"], line["amount"]["value"] = price, "7140.00"
    po["total"]["value"] = "19090.00"
    return q


def test_a_new_approved_po_revision_with_the_price_closes_rule_008(mismatch):
    payload, _ = mismatch
    state, _ = v2_run(new_po_revision(payload), transaction_id="TX-S4C")
    assert price_rule(state)[0] == "PASSED"
    assert rule_table(state)["RULE-011"][0] == "PASSED"  # the PO total follows the revision
    open_rules = {rid for rid, (st, _l, _s) in rule_table(state).items() if st not in ("PASSED", "NOT_APPLICABLE")}
    assert open_rules == {"RULE-012"}  # only the unrelated packing-list package count is left


def test_a_new_po_revision_that_is_not_approved_does_not_close_it(mismatch):
    payload, _ = mismatch
    state, _ = v2_run(new_po_revision(payload, approved=False), transaction_id="TX-S4C")
    assert rule_table(state)["RULE-001"][0] == "FAILED"  # no approved baseline
    assert state["policy_gate"]["readiness"] == "BLOCKED"


def test_a_new_po_revision_with_a_different_price_still_fails_rule_008(mismatch):
    payload, _ = mismatch
    state, _ = v2_run(new_po_revision(payload, price="6.10"), transaction_id="TX-S4C")
    assert price_rule(state)[0] == "FAILED"


# ---- evidence that is no longer valid ------------------------------------------------------------ #
@pytest.mark.parametrize("over, code", [
    pytest.param(dict(status="revoked", revoked_by="controller", revoked_reason="email withdrawn"), "fact_revoked",
                 id="revoked"),
    pytest.param(dict(snapshot_hash="snapshot-OLD-0123456789"), "stale_snapshot", id="snapshot-changed"),
    pytest.param(dict(doc_revision=1), "revision_mismatch", id="po-revision-changed"),
    pytest.param(dict(proposed_value="6.10"), "mismatched_evidence", id="email-does-not-say-it"),
    pytest.param(dict(source_ref="email:e2-9"), "unknown_evidence", id="email-not-in-registry"),
])
def test_expired_or_unsupported_evidence_is_refused(mismatch, over, code):
    payload, _ = mismatch
    with pytest.raises(ConfirmedFactError) as e:
        attach(payload, [fact(payload, **over)])
    assert e.value.code == code


def test_after_the_po_changes_the_old_confirmation_no_longer_attaches(mismatch):
    payload, _ = mismatch
    old = fact(payload)  # bound to PO revision 2 and snapshot A
    revised = new_po_revision(payload)
    with pytest.raises(ConfirmedFactError) as e:
        attach(revised, [old], snapshot="snapshot-B-0123456789")
    assert e.value.code in ("stale_snapshot", "revision_mismatch")


def test_a_refused_confirmation_leaves_the_result_as_without_it(mismatch):
    payload, before = mismatch
    with pytest.raises(ConfirmedFactError):
        attach(payload, [fact(payload, snapshot_hash="snapshot-OLD-0123456789")])
    again, _ = v2_run(payload, transaction_id="TX-S4C")  # nothing was attached, so the run is the same run
    assert rule_table(again) == rule_table(before)


def test_bank_details_can_never_be_confirmed_this_way(mismatch):
    payload, _ = mismatch
    for field in ("account_number", "swift", "beneficiary_name", "po_approved"):
        with pytest.raises(ValueError):
            fact(payload, field=field)
