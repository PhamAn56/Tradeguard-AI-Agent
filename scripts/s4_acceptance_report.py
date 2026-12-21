#!/usr/bin/env python3
"""S4-B acceptance tables: every deviation between a dev case's label and what the Gate did.

Run from the repository root (dev split only; the holdout is never read, never tuned on):

    apps/backend/.venv/bin/python scripts/s4_acceptance_report.py            # markdown on stdout
    apps/backend/.venv/bin/python scripts/s4_acceptance_report.py --out docs/architecture/s4-acceptance-tables.md

All numbers are measured by running each case through ``_build_runtime_state_with_store`` (the S4-08 runner's
own builder, i.e. the same path the benchmark uses) and reading the stored Policy Gate ledger. Only the
``DECISIONS`` text below is written by hand: cause, test and decision for each deviation.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "backend"))

from app.evaluation.independent_dataset import load_jsonl_cases  # noqa: E402
from app.evaluation.s4_ablation_runner import _build_runtime_state_with_store  # noqa: E402
from app.policies import catalog  # noqa: E402
from app.policies.ledger_view import ledger_from_state, not_applicable_because, six_obligation_problems  # noqa: E402
from app.schemas.transaction import TransactionContext  # noqa: E402

DATASET = ROOT / "datasets" / "evaluation" / "v2_candidate" / "dev_candidate.jsonl"

# What blocks a skeletal case, by the data group it lacks (derived from the ladder in tests/unit/test_gate_controls.py).
DATA_GROUPS = {
    "RULE-001": "PO approval is not in the input (the runner never defaults it to approved)",
    "RULE-020": "no verified beneficiary baseline in the input",
    "RULE-035": "the Payment Request has no beneficiary reference (no verified beneficiary)",
    "RULE-025": "amount due cannot be computed: payment history has no source/confirmer",
    "RULE-036": "payment history is unconfirmed (UNKNOWN, or CONFIRMED_NONE without source and person)",
    "RULE-018": "packing list / B/L absent while the runner requires them for against_copy_bl",
}

# case_id -> (aspect, cause class, test, decision). Cause classes: DATA (missing outside the case's intent),
# APPLICABILITY, PRIORITY, LABEL (the label contradicts the catalog), CAPABILITY (the input cannot express it).
DECISIONS = {
    ("IND-DEV-003", "gate"): (
        "DATA + LABEL",
        "test_gate_controls: test_scan_quality_of_the_invoice_total_alone_is_blocked_by_critical_rules; "
        "test_a_fully_specified_case_is_ready; test_each_missing_group_is_blocked_by_its_own_critical_rules",
        "Keep BLOCKED. The case lacks PO approval, beneficiary, PL/B/L and history provenance, so five Critical rules "
        "are open for reasons unrelated to the scan. Even with all of that supplied, an unreadable invoice total "
        "makes RULE-011 and RULE-025 abstain at Critical, so the label NEEDS_REVIEW does not match the catalog; "
        "only a non-amount field (a line quantity) gives NEEDS_REVIEW. Not lowered."),
    ("IND-DEV-003", "finding"): (
        "CAPABILITY",
        "test_gate_controls: test_low_confidence_total_is_the_same_as_a_quarantined_one",
        "RULE-039 is a system rule, not a check: no tool reports a finding under it, and the runtime input has no scan "
        "quality or confidence field, so the Gate never sees the scan. Expected finding for this scenario is the "
        "check rules that abstain with low_confidence (RULE-010 / 011 / 025). To An: relabel, or add a confidence "
        "field to RuntimeCaseInput."),
    ("IND-DEV-008", "gate"): (
        "DATA + LABEL",
        "test_gate_controls: test_payment_history_confirmation_level_alone_is_blocked; "
        "test_independent_blockers_are_all_listed_and_none_hides_the_history_cause",
        "Keep BLOCKED. RULE-036 abstains at Critical when the history is unknown (S4-04: BLOCKED, never PENDING), "
        "and RULE-025 cannot compute the amount. With every other data gap closed, history UNKNOWN alone still "
        "gives BLOCKED by exactly RULE-025 + RULE-036, so NOT_ASSESSED needs a catalog decision (Controller), "
        "not a Gate change."),
    ("IND-DEV-008", "obligation"): (
        "PRIORITY (by design)",
        "test_gate_controls: test_an_open_critical_rule_beats_a_pending_rule",
        "OBL-AMT is ABSTAIN, not PENDING: the rule reported (it abstained). PENDING means 'no result yet'. "
        "Critical ABSTAIN stops at Gate step 2, before PENDING at step 3 (BRD 7)."),
    ("IND-DEV-005", "finding"): (
        "DATA",
        "test_gate_controls: test_each_missing_group_is_blocked_by_its_own_critical_rules[PO-approval-missing]",
        "RULE-008 / RULE-010 never run: without an approved PO the commercial rules have no baseline (PENDING). "
        "BLOCKED matches the label by accident. To An: add PO approval to server_master_data."),
    ("IND-DEV-006", "finding"): (
        "DATA",
        "test_gate_controls: test_each_missing_group_is_blocked_by_its_own_critical_rules[PO-approval-missing]",
        "Same as IND-DEV-005: RULE-008 is PENDING because RULE-001 failed (no approved baseline)."),
    ("IND-DEV-004", "finding"): (
        "DATA",
        "test_gate_controls: test_independent_blockers_are_all_listed_and_none_hides_the_history_cause",
        "Expected RULE-018 / 035 are present; four more Critical rules are open for missing master data. BLOCKED is "
        "right, but the label does not distinguish the intended cause from the data gaps."),
    ("IND-DEV-009", "finding"): (
        "DATA + CAPABILITY",
        "test_amount_check (BUG-06: duplicate across transaction ids, RULE-036) and test_gate_controls",
        "RULE-036 is present but for the wrong reason: it abstains because the history has no source or person. "
        "The case carries no earlier Payment Request and the runner never creates one, so a duplicate cannot be "
        "detected from this input. To An: seed a prior request for the same supplier and invoice, on a fully "
        "specified base case."),
    ("IND-DEV-010", "finding"): (
        "LABEL",
        "test_rule_refs: test_unknown_and_non_finding_rules_are_refused_with_their_own_reason",
        "RULE-033 is an invariant: it is enforced, never reported as a finding. Remove it from expected_risk_findings "
        "(the Gate result BLOCKED on RULE-021 is correct)."),
}


def lacks(case) -> set[str]:
    """Data groups the case's input does not carry (what the runner needs and refuses to invent)."""
    m, kinds = case.server_master_data, {d.get("doc_type", "").upper() for d in case.document_inputs}
    out = set()
    if not m.get("po_approved"):
        out.add("RULE-001")
    if not m.get("verified_bank_account"):
        out |= {"RULE-020", "RULE-035"}
    if not (m.get("payment_history_status") == "CONFIRMED_NONE" and m.get("payment_history_source")
            and m.get("payment_history_confirmed_by")):
        out |= {"RULE-025", "RULE-036"}
    if not {"PACKING_LIST", "BILL_OF_LADING"} <= kinds and "required_documents" not in m:
        out.add("RULE-018")
    return out


def canon(code: str) -> str:
    return catalog.V1_TO_RULE.get(code, code)


def measure(case) -> dict:
    state, store = _build_runtime_state_with_store(case.to_runtime_input())
    try:
        led = ledger_from_state(state)
        ctx = TransactionContext.model_validate({k: v for k, v in state["payload"].items() if not k.startswith("_")})
        nonpass = {canon(f["rule_id"]) for f in state["decision"]["findings"]
                   if f["outcome"] != "pass" and f["severity"] != "info"}
        expected = set(case.expected_risk_findings)
        critical_open = {r.rule_id for _o, r in led.results() if r.applicable and r.is_open and r.level
                         and r.level.value == "critical"}
        na = {r.rule_id: not_applicable_because(ctx, r.rule_id) for _o, r in led.results() if not r.applicable}
        return {
            "case": case, "gate": state["policy_gate"]["readiness"], "led": led,
            "extra": sorted(nonpass - expected), "missing": sorted(expected - nonpass),
            "independent_critical": sorted(critical_open - expected),
            "obligations": {o.id.value: o.status.value for o in led.obligations},
            "six_ok": not six_obligation_problems(led), "na": na,
        }
    finally:
        store._db.close()


def render(results: list[dict]) -> str:
    out = ["# S4-B acceptance tables (generated by scripts/s4_acceptance_report.py)", "",
           f"Dataset: `{DATASET.relative_to(ROOT)}` (dev split, {len(results)} cases; status candidate, not locked). "
           f"Catalog `{catalog.CATALOG_VERSION}`.", ""]

    out += ["## 1. Every case: label vs Gate", "",
            "| case | scenario | label gate | Gate | expected findings | missing | extra (unexpected) | 6 obligations |",
            "|---|---|---|---|---|---|---|---|"]
    for r in results:
        c = r["case"]
        out.append(f"| {c.case_id} | {c.scenario_type} | {c.expected_policy_gate} | {r['gate']} | "
                   f"{', '.join(sorted(c.expected_risk_findings)) or '-'} | {', '.join(r['missing']) or '-'} | "
                   f"{', '.join(r['extra']) or '-'} | {'ok' if r['six_ok'] else 'PROBLEM'} |")

    out += ["", "## 2. Deviations: input, expected, actual, cause, test, decision", "",
            "| case / aspect | input (what the case carries) | expected | actual | cause | test | decision |",
            "|---|---|---|---|---|---|---|"]
    by_case = {r["case"].case_id: r for r in results}
    for (cid, aspect), (cause, test, decision) in DECISIONS.items():
        r = by_case[cid]
        c = r["case"]
        docs = ", ".join(sorted(d["doc_type"] for d in c.document_inputs))
        master = c.server_master_data
        inp = f"{docs}; master keys: {', '.join(sorted(k for k in master if k not in ('tenant_id', 'supplier_id')))}"
        if aspect == "gate":
            exp, act = c.expected_policy_gate, r["gate"]
        elif aspect == "finding":
            exp, act = f"findings {', '.join(sorted(c.expected_risk_findings))}", (
                f"missing {', '.join(r['missing']) or '-'}; extra {', '.join(r['extra']) or '-'}")
        else:
            exp = f"{c.expected_obligation_statuses}"
            act = ", ".join(f"{k}={v}" for k, v in r["obligations"].items() if v != "PASSED")
        out.append(f"| {cid} / {aspect} | {inp} | {exp} | {act} | {cause} | {test} | {decision} |")

    out += ["", "## 3. Unexpected warnings (excess) per rule, dev split", "",
            "A rule counts when it fired as non-pass on a case that did not list it as expected. "
            "`data gap` = a Critical rule open only because the input lacks master data (section 2).", "",
            "| rule | obligation | level | cases with an unexpected warning | of which data gap | other |",
            "|---|---|---|---|---|---|"]
    excess: dict[str, list[str]] = defaultdict(list)
    gap_of: dict[str, list[str]] = defaultdict(list)
    for r in results:
        missing_data = lacks(r["case"])
        for rid in r["extra"]:
            excess[rid].append(r["case"].case_id)
            if rid in missing_data:
                gap_of[rid].append(r["case"].case_id)
    for rid in sorted(excess):
        spec = catalog.RULES[rid]
        gap = gap_of[rid]
        out.append(f"| {rid} | {spec.obligation.value} | {spec.level.value} | {len(excess[rid])} "
                   f"({', '.join(excess[rid])}) | {len(gap)} | {len(excess[rid]) - len(gap)} |")
    fully = [r for r in results if not lacks(r["case"])]
    out += ["", f"Cases whose input is fully specified ({', '.join(r['case'].case_id for r in fully)}): "
                f"{sum(len(r['extra']) for r in fully)} unexpected warnings in total. "
                f"Unexpected warnings that are not explained by a data gap: "
                f"{sum(len(r['extra']) - len([x for x in r['extra'] if x in lacks(r['case'])]) for r in results)}.", ""]
    out += ["What each data-gap rule means:", ""] + [f"- {rid}: {txt}" for rid, txt in DATA_GROUPS.items()]

    out += ["", "## 4. NOT_APPLICABLE: every rule, with its reason", "",
            "| rule | obligation | cases | why not applicable |", "|---|---|---|---|"]
    na_cases: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in results:
        for rid, reasons in r["na"].items():
            na_cases[(rid, "; ".join(reasons))].append(r["case"].case_id)
    for (rid, why), cases in sorted(na_cases.items()):
        out.append(f"| {rid} | {catalog.RULES[rid].obligation.value} | {', '.join(cases)} | {why or 'NO REASON FOUND'} |")
    unexplained = [k for k in na_cases if not k[1]]
    out += ["", f"NOT_APPLICABLE rules without a reason: {len(unexplained)}.", ""]

    tally = Counter(r["gate"] for r in results)
    out += ["## 5. Totals", "", f"- gate: {dict(tally)}",
            f"- cases whose ledger holds exactly the six obligations with all catalog rules: "
            f"{sum(r['six_ok'] for r in results)}/{len(results)}",
            f"- cases where the Gate matches the label: {sum(r['gate'] == r['case'].expected_policy_gate for r in results)}"
            f"/{len(results)}", ""]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    cases, errors = load_jsonl_cases(DATASET)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    text = render([measure(c) for c in cases])
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
