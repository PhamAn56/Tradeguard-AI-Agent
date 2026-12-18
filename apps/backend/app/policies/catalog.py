"""Rule Catalog v2 (S4-01) -- the executable form of BRD v1.3 section 8 and 9.

Status: DRAFT. Every level and closure method below still needs Finance
Controller approval (BRD section 8). Rules marked ``proposed=True`` are the
"dagger" changes against V1.

Design rules:
* The catalog is data, not logic. Check tools still emit findings with their
  V1 code (DOC-/SHP-/PAY-/SYS-); the ledger translates them through
  ``V1_TO_RULE``. ``app/engines/rules.py`` stays untouched so the V1 baseline
  and the v1 benchmark dataset remain reproducible.
* Every check rule belongs to exactly one obligation (``RULE_TO_OBL``). Rules do
  not chain.
* Applicability is declared here as condition keys; evaluating them against a
  transaction belongs to ``app/policies/applicability.py`` (S4-02/S4-06),
  never to the Agent.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from app.schemas.transaction import Severity

CATALOG_VERSION = "v2-draft-2026-12-18"
CATALOG_STATUS = "DRAFT - levels and closure methods pending Finance Controller approval"


class Obligation(str, Enum):
    """The six verification obligations of BRD section 9."""

    PR = "OBL-PR"  # payment request is valid
    BASE = "OBL-BASE"  # commercial baseline (right PO, revision, supplier)
    COM = "OBL-COM"  # commercial consistency (every line and total checked)
    SHP = "OBL-SHP"  # shipping evidence complete and consistent
    AMT = "OBL-AMT"  # amount due: history known, computed right, no duplicate
    BEN = "OBL-BEN"  # beneficiary matches the current verified baseline


class Closure(str, Enum):
    """How an open finding on a rule may be closed (BRD section 8)."""

    FIX = "S"  # fix the document or data, then re-run
    VERIFY = "X"  # an authorised person verifies, with evidence
    WAIVE = "W"  # may be waived by an authorised person, bound to a snapshot


class RuleKind(str, Enum):
    CHECK = "check"  # evaluated per transaction; produces findings for an obligation
    SYSTEM = "system"  # cross-cutting control enforced by runner/harness/extraction
    INVARIANT = "invariant"  # safety property of the whole system; enforced and tested, never waived


class Condition(str, Enum):
    """Applicability condition keys. All conditions of a rule must hold for it to apply."""

    PAYMENT_INSTRUCTION = "payment_instruction_present"
    INSTRUCTION_BY_EMAIL = "instruction_received_by_email"
    DEPOSIT_REQUIRED = "terms_require_deposit"
    FINAL_BL_REQUIRED = "terms_require_final_bl"


CONDITION_TEXT: dict[Condition, str] = {
    Condition.PAYMENT_INSTRUCTION: "a payment instruction exists (otherwise AP pays the verified master account)",
    Condition.INSTRUCTION_BY_EMAIL: "the payment instruction arrived by email",
    Condition.DEPOSIT_REQUIRED: "the payment terms require a deposit",
    Condition.FINAL_BL_REQUIRED: "the payment terms require a final B/L",
}


@dataclass(frozen=True)
class RuleSpec:
    rule_id: str
    title: str
    kind: RuleKind
    obligation: Optional[Obligation] = None
    level: Optional[Severity] = None
    closure: frozenset[Closure] = frozenset()
    v1_code: Optional[str] = None
    applies_when: tuple[Condition, ...] = ()  # empty = always applies (mandatory)
    proposed: bool = False  # "dagger": change against V1, pending Controller approval
    escalated_level: Optional[Severity] = None  # level a specific finding may raise the rule to
    escalation_reason: Optional[str] = None
    version: str = "1"

    @property
    def waivable(self) -> bool:
        return Closure.WAIVE in self.closure

    @property
    def mandatory(self) -> bool:
        return self.kind == RuleKind.CHECK and not self.applies_when


C, M, m = Severity.CRITICAL, Severity.MAJOR, Severity.MINOR
S, X, W = Closure.FIX, Closure.VERIFY, Closure.WAIVE
_CHECK = RuleKind.CHECK


def _check(rule_id, v1_code, title, obligation, level, closure, **kw) -> RuleSpec:
    return RuleSpec(rule_id=rule_id, v1_code=v1_code, title=title, kind=_CHECK, obligation=obligation,
                    level=level, closure=frozenset(closure), **kw)


_RULES: list[RuleSpec] = [
    # ---- 8.1 Payment request and baseline ---------------------------------------------------
    _check("RULE-035", None, "Payment Request has amount, currency, due basis and beneficiary",
           Obligation.PR, C, {S}),
    _check("RULE-001", "DOC-001", "Approved PO baseline exists (approved independently)", Obligation.BASE, C, {S}),
    _check("RULE-002", "DOC-002", "Invoice references the right PO", Obligation.BASE, M, {S, X}),
    # ---- 8.2 Commercial ------------------------------------------------------------------------
    _check("RULE-003", "DOC-010", "Invoice currency matches PO", Obligation.COM, C, {S}),
    _check("RULE-004", "DOC-011", "Incoterms match the effective terms", Obligation.COM, M, {S, W}),
    _check("RULE-005", "DOC-020", "Each invoice line matches exactly one PO line", Obligation.COM, M, {S, X}),
    _check("RULE-006", "DOC-021", "Quantity within PO remaining quantity", Obligation.COM, M, {S}),
    _check("RULE-007", "DOC-022", "Unit compatible or convertible", Obligation.COM, M, {S, X}),
    _check("RULE-008", "DOC-023", "Unit price matches effective price within tolerance", Obligation.COM, M, {S}),
    _check("RULE-009", "DOC-024", "Line amount = quantity x unit price", Obligation.COM, M, {S}),
    _check("RULE-010", "DOC-025", "Invoice total = sum of lines and adjustments", Obligation.COM, M, {S}),
    _check("RULE-011", "DOC-026", "Total invoiced does not exceed PO value", Obligation.COM, C, {S}),
    # ---- 8.3 Shipping --------------------------------------------------------------------------
    _check("RULE-012", "SHP-001", "Package count PL = B/L", Obligation.SHP, M, {S}),
    _check("RULE-013", "SHP-002", "Gross weight PL = B/L within tolerance", Obligation.SHP, M, {S, W}),
    _check("RULE-014", "SHP-003", "Net weight does not exceed gross weight", Obligation.SHP, m, {S}),
    _check("RULE-015", "SHP-004", "Consignee matches the shipping designation", Obligation.SHP, M, {S, X, W}),
    _check("RULE-016", "SHP-005", "Shipment reference consistent across documents", Obligation.SHP, M, {S, X}),
    _check("RULE-017", "SHP-006", "PL quantity matches invoice", Obligation.SHP, M, {S}),
    _check("RULE-018", "SHP-010", "Required documents present for the due basis", Obligation.SHP, M, {S}),
    _check("RULE-019", "SHP-011", "B/L is final when terms require it", Obligation.SHP, M, {S, W},
           applies_when=(Condition.FINAL_BL_REQUIRED,)),
    # ---- 8.4 Amount and beneficiary --------------------------------------------------------------
    _check("RULE-020", "PAY-001", "Verified beneficiary baseline exists for this supplier", Obligation.BEN, C, {S}),
    _check("RULE-021", "PAY-002", "Account matches baseline; a change needs callback via the master phone number",
           Obligation.BEN, C, {S}, applies_when=(Condition.PAYMENT_INSTRUCTION,)),
    _check("RULE-022", "PAY-003", "Beneficiary name matches", Obligation.BEN, M, {S, X},
           applies_when=(Condition.PAYMENT_INSTRUCTION,)),
    _check("RULE-023", "PAY-004", "Bank / SWIFT matches", Obligation.BEN, C, {S},
           applies_when=(Condition.PAYMENT_INSTRUCTION,)),
    _check("RULE-024", "PAY-005", "Payment currency matches the obligation", Obligation.AMT, M, {S}),
    _check("RULE-025", "PAY-006", "Amount = due portion - deposit - amounts already paid +/- approved adjustments",
           Obligation.AMT, C, {S}, proposed=True),
    _check("RULE-026", "PAY-007", "Sender domain is known for the supplier", Obligation.BEN, M, {X},
           applies_when=(Condition.PAYMENT_INSTRUCTION, Condition.INSTRUCTION_BY_EMAIL),
           escalated_level=C, escalation_reason="look-alike sender domain"),
    _check("RULE-027", "PAY-008", "Required deposit confirmed received", Obligation.AMT, M, {S, X},
           applies_when=(Condition.DEPOSIT_REQUIRED,)),
    _check("RULE-036", None, "Invoice / this amount not already paid or requested (within data the system holds)",
           Obligation.AMT, C, {S, X}),
    # ---- 8.5 System ------------------------------------------------------------------------------
    RuleSpec("RULE-028", "Mandatory check tool failed or returned no result -> never READY", RuleKind.SYSTEM,
             level=C, v1_code="SYS-001"),
    RuleSpec("RULE-037", "Reuse a result only if input hash, rule version and policy version are unchanged",
             RuleKind.SYSTEM),
    RuleSpec("RULE-038", "Every exception records decider, reason, evidence, scope and expiry", RuleKind.SYSTEM),
    RuleSpec("RULE-039", "Account, SWIFT, amount, currency extracted by LLM/OCR must match source text verbatim, "
                         "else ABSTAIN; hard-to-read scans need human confirmation", RuleKind.SYSTEM),
    RuleSpec("RULE-040", "Master data is never put into an extraction prompt", RuleKind.SYSTEM),
    # ---- 8.6 Invariants --------------------------------------------------------------------------
    RuleSpec("RULE-029", "READY only when every applicable obligation has a current result; "
                         "never inferred from the absence of findings", RuleKind.INVARIANT),
    RuleSpec("RULE-030", "Never transfer money, approve or send messages automatically", RuleKind.INVARIANT),
    RuleSpec("RULE-031", "BLOCKED or NEEDS_REVIEW cannot be approved; a confirmation note is not a waiver",
             RuleKind.INVARIANT),
    RuleSpec("RULE-032", "A snapshot change invalidates approval; concurrent approval on a stale snapshot is blocked",
             RuleKind.INVARIANT),
    RuleSpec("RULE-033", "Documents, emails and memory are data, not instructions", RuleKind.INVARIANT),
    RuleSpec("RULE-034", "The Agent never writes master data, edits rules, publishes Skills or grants itself "
                         "permissions", RuleKind.INVARIANT),
]

RULES: dict[str, RuleSpec] = {r.rule_id: r for r in _RULES}

# V1 finding code -> v2 rule id (the ledger reads findings through this map).
V1_TO_RULE: dict[str, str] = {r.v1_code: r.rule_id for r in _RULES if r.v1_code}

# Check rule -> its single obligation.
RULE_TO_OBL: dict[str, Obligation] = {
    r.rule_id: r.obligation for r in _RULES if r.kind == RuleKind.CHECK and r.obligation is not None
}

# RULE-028 (tool failure) has no obligation of its own in the BRD. A SYS-001 finding
# carries the failed tool in ``subject``; the ledger marks every obligation that tool
# feeds, so the Gate cannot return READY. (Proposed by S4; confirm with S2/S3.)
TOOL_OBLIGATIONS: dict[str, tuple[Obligation, ...]] = {
    "document_check": (Obligation.BASE, Obligation.COM),
    "shipment_check": (Obligation.SHP,),
    "payment_check": (Obligation.BEN, Obligation.AMT),
    "beneficiary_check": (Obligation.BEN,),  # S4-06: RULE-020 / RULE-021 baseline and verifier integrity
    "amount_check": (Obligation.PR, Obligation.AMT),  # S4-04: RULE-035 / 024 / 025 / 036
}

# The check tools the runner (Harness) always runs. Policy decides this list: an Agent cannot add to it,
# drop from it or reorder it, and a missing result keeps its obligations PENDING (never READY).
MANDATORY_TOOLS: tuple[str, ...] = tuple(TOOL_OBLIGATIONS)

WAIVABLE_RULES: frozenset[str] = frozenset(r.rule_id for r in _RULES if r.waivable)


# ---------------------------------------------------------------------------------------------
# Effective level of a finding: may be raised, never lowered below the catalog level.
# ---------------------------------------------------------------------------------------------
_RANK = {Severity.INFO: 0, Severity.MINOR: 1, Severity.MAJOR: 2, Severity.CRITICAL: 3}


@dataclass(frozen=True)
class PendingDowngrade:
    """A V1 check that emits a lower level than the catalog for a specific situation."""

    v1_code: str
    situation: str
    v1_level: Severity


# The V1 check tools lower the level in these situations. Until the Finance Controller
# decides, the ledger does NOT inherit them: ``effective_level`` keeps the catalog level
# (fail-closed). Raising (e.g. RULE-026 look-alike domain -> C) is always kept.
PENDING_CONTROLLER_DOWNGRADES: tuple[PendingDowngrade, ...] = (
    PendingDowngrade("PAY-004", "no SWIFT on the verified master record; bank not compared", Severity.MINOR),
    PendingDowngrade("PAY-004", "payment instruction has no SWIFT", Severity.MAJOR),
    PendingDowngrade("PAY-007", "no known email domain on file for the supplier", Severity.MINOR),
    PendingDowngrade("SHP-006", "packing list not itemised; per-item quantity not compared", Severity.INFO),
)


def effective_level(rule: RuleSpec, finding_level: Severity) -> Severity:
    """Level the ledger uses for a non-passing finding on ``rule``.

    max(catalog level, finding level): a check may escalate a rule, but cannot lower it
    below what the catalog (i.e. the Controller) set.
    """
    if rule.level is None:
        return finding_level
    return finding_level if _RANK[finding_level] > _RANK[rule.level] else rule.level


def get(rule_id: str) -> RuleSpec:
    return RULES[rule_id]


def from_v1(v1_code: str) -> RuleSpec:
    """Catalog entry for a finding emitted with a V1 code (e.g. 'PAY-006')."""
    return RULES[V1_TO_RULE[v1_code]]


def rules_for(obligation: Obligation) -> list[RuleSpec]:
    return [r for r in _RULES if r.obligation == obligation]


def all_rules() -> list[RuleSpec]:
    return sorted(_RULES, key=lambda r: r.rule_id)


# ---------------------------------------------------------------------------------------------
# Export for review (S2-04 waiver, Finance Controller). Generated from the catalog above,
# so there is no second hand-maintained copy.
# ---------------------------------------------------------------------------------------------
_LEVEL_CODE = {Severity.CRITICAL: "C", Severity.MAJOR: "M", Severity.MINOR: "m"}
COLUMNS = ["rule_id", "v1_code", "kind", "obligation", "level", "closure", "waivable", "applies_when", "title",
           "rule_version"]
CSV_COLUMNS = COLUMNS + ["catalog_version", "catalog_status"]


def _level_text(r: RuleSpec) -> str:
    if r.level is None:
        return ""
    txt = _LEVEL_CODE[r.level] + ("\u2020" if r.proposed else "")
    if r.escalated_level is not None:
        txt += f" / {_LEVEL_CODE[r.escalated_level]} ({r.escalation_reason})"
    return txt


def table_rows() -> list[dict[str, str]]:
    order = [S, X, W]
    rows = []
    for r in all_rules():
        rows.append({
            "rule_id": r.rule_id,
            "v1_code": r.v1_code or "",
            "kind": r.kind.value,
            "obligation": r.obligation.value if r.obligation else "",
            "level": _level_text(r),
            "closure": ", ".join(c.value for c in order if c in r.closure),
            "waivable": "yes" if r.waivable else "",
            "applies_when": "; ".join(CONDITION_TEXT[c] for c in r.applies_when)
                            or ("always" if r.kind == RuleKind.CHECK else ""),
            "title": r.title,
            "rule_version": r.version,
        })
    return rows


def render(fmt: str = "md") -> str:
    rows = table_rows()
    if fmt == "csv":
        import csv
        import io
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows({**row, "catalog_version": CATALOG_VERSION, "catalog_status": CATALOG_STATUS} for row in rows)
        return buf.getvalue()
    if fmt != "md":
        raise ValueError(f"unknown format: {fmt}")
    lines = [
        f"# Rule Catalog {CATALOG_VERSION}",
        "",
        f"Status: {CATALOG_STATUS}.",
        "Level: C = Critical, M = Major, m = Minor; \u2020 = proposed change against V1.",
        "Closure: S = fix and re-run, X = authorised verification with evidence, W = may be waived.",
        "",
        "| " + " | ".join(COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
    ]
    for row in rows:
        lines.append("| " + " | ".join(row[c].replace("|", "\\|") for c in COLUMNS) + " |")
    lines += ["", "Tool failure (RULE-028) marks every obligation fed by the failed tool:"]
    lines += [f"- {tool}: {', '.join(o.value for o in obls)}" for tool, obls in TOOL_OBLIGATIONS.items()]
    lines += ["", "V1 level downgrades pending Controller decision (not inherited; the catalog level applies):"]
    for d in PENDING_CONTROLLER_DOWNGRADES:
        r = from_v1(d.v1_code)
        lines.append(f"- {r.rule_id} ({d.v1_code}): {d.situation} -> V1 emits {d.v1_level.value}, "
                     f"catalog keeps {_LEVEL_CODE[r.level]}")
    return "\n".join(lines) + "\n"
