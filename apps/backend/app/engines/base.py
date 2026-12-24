"""Shared plumbing for check tools: emit findings, abstain on missing / low-confidence data."""

from __future__ import annotations

from collections.abc import Iterable

from app.engines import rules
from app.schemas.transaction import (
    CheckConfig,
    Evidence,
    Finding,
    Outcome,
    Severity,
    Sourced,
)


def _fmt(v: object) -> str | None:
    if v is None:
        return None
    if isinstance(v, Sourced):
        v = v.value
    return None if v is None else str(v)


class Emitter:
    """Collects findings for one check run.

    Every rule evaluation produces exactly one finding per subject, including
    PASS, so the benchmark (H02) can count TN/FP per rule opportunity.
    """

    def __init__(self, check: str, cfg: CheckConfig):
        self.check = check
        self.cfg = cfg
        self.findings: list[Finding] = []

    # ------------------------------------------------------------------ #
    def _rule(self, rule_id: str):
        """Rule metadata (``version``, ``severity``). V2-only tools override this."""
        return rules.get(rule_id)

    def emit(
        self,
        rule_id: str,
        outcome: Outcome,
        message: str,
        *,
        subject: str | None = None,
        expected: object = None,
        actual: object = None,
        sources: Iterable[Sourced | None] = (),
        extra_evidence: Iterable[Evidence] = (),
        reason_code: str | None = None,
        severity: Severity | None = None,
    ) -> Finding:
        rule = self._rule(rule_id)
        srcs = [s for s in sources if s is not None]
        evidence = [s.source for s in srcs if s.source is not None] + list(extra_evidence)
        confs = [s.confidence for s in srcs if s.confidence is not None]
        sev = severity or rule.severity
        if outcome == Outcome.PASS and severity is None:
            sev = Severity.INFO
        f = Finding(
            rule_id=rule_id,
            rule_version=rule.version,
            check=self.check,
            outcome=outcome,
            severity=sev,
            message=message,
            subject=subject,
            expected=_fmt(expected),
            actual=_fmt(actual),
            evidence=evidence,
            confidence=min(confs) if confs else None,
            reason_code=reason_code,
        )
        self.findings.append(f)
        return f

    def ok(self, rule_id: str, message: str, **kw) -> Finding:
        return self.emit(rule_id, Outcome.PASS, message, **kw)

    def fail(self, rule_id: str, message: str, **kw) -> Finding:
        kw.setdefault("reason_code", "mismatch")
        return self.emit(rule_id, Outcome.FAIL, message, **kw)

    def abstain(self, rule_id: str, message: str, **kw) -> Finding:
        return self.emit(rule_id, Outcome.ABSTAIN, message, **kw)

    # ------------------------------------------------------------------ #
    def require(self, rule_id: str, subject: str | None = None, **fields: Sourced | None) -> bool:
        """True if every field is present and confident enough.

        Otherwise emits ABSTAIN (missing_field / low_confidence) and returns
        False, so the caller never compares guessed values.
        """
        missing = [n for n, s in fields.items() if s is None or s.missing]
        if missing:
            self.abstain(
                rule_id,
                f"Cannot evaluate: missing {', '.join(missing)}",
                subject=subject,
                sources=fields.values(),
                reason_code="missing_field",
            )
            return False
        low = [
            n for n, s in fields.items()
            if s is not None and s.confidence is not None and s.confidence < self.cfg.min_confidence
        ]
        if low:
            self.abstain(
                rule_id,
                f"Cannot evaluate: low extraction confidence on {', '.join(low)}",
                subject=subject,
                sources=fields.values(),
                reason_code="low_confidence",
            )
            return False
        return True


class RuleTableEmitter(Emitter):
    """Emitter for V2-only tools: rule metadata (``severity``, ``version``) comes from a table the tool
    owns, so the V1 rule catalog (``engines/rules.py``) does not have to know the RULE-xxx ids."""

    def __init__(self, check: str, cfg: CheckConfig, table: dict):
        super().__init__(check, cfg)
        self._table = table

    def _rule(self, rule_id: str):
        return self._table[rule_id]
