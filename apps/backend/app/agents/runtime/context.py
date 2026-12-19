"""Server-owned execution context for one Agent run (INT-03 contract, S3 side).

The model never holds permissions. It asks to activate one *eligible* skill
(``select_skill``); the harness then exposes only that skill's tools. Eligible
= implemented, investigation mode, and activated by an obligation that is open
in the ledger right now. Switching skill is allowed (bounded); a tool outside
the active skill is denied before it runs.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from app.skills.registry.loader import Skill

# Always available while a run is open: look at the ledger, choose a skill, stop.
BASE_TOOLS = frozenset({"select_skill", "read_ledger", "finish"})
CLOSED_STATUSES = frozenset({"PASSED", "WAIVED", "NOT_APPLICABLE"})
MAX_SKILL_SWITCHES = 4


@dataclass
class ExecutionContext:
    tenant_id: str | None
    run_id: str | None
    transaction_id: str | None
    snapshot: str | None  # context_hash of the verified snapshot
    open_obligations: list[str]
    eligible: dict[str, Skill]
    principal: str = "agent"
    active_skill_id: str | None = None
    switches: int = 0
    execution_id: str = field(default_factory=lambda: f"exe_{uuid.uuid4().hex[:12]}")
    history: list[dict] = field(default_factory=list)  # activations, for the trace
    # the live allowlist object handed to the harness dispatcher; mutated in place on activation
    allowed: set[str] = field(default_factory=lambda: set(BASE_TOOLS))

    @property
    def active(self) -> Skill | None:
        return self.eligible.get(self.active_skill_id) if self.active_skill_id else None

    def activate(self, skill_id: str, reason: str) -> Skill:
        if skill_id not in self.eligible:
            raise ValueError(f"{skill_id} is not eligible for the open obligations {self.open_obligations}; "
                             f"eligible: {sorted(self.eligible)}")
        if skill_id != self.active_skill_id:
            if self.active_skill_id is not None:
                self.switches += 1
                if self.switches > MAX_SKILL_SWITCHES:
                    raise ValueError(f"more than {MAX_SKILL_SWITCHES} skill switches in one run")
            self.active_skill_id = skill_id
            self.history.append({"skill_id": skill_id, "reason": reason[:300]})
        self.allowed.clear()
        self.allowed.update(BASE_TOOLS | set(self.eligible[skill_id].tools))
        return self.eligible[skill_id]

    def catalog(self) -> list[dict]:
        """What the model is told about the skills it may activate (no tools leak before activation)."""
        return [{"skill_id": s.skill_id, "name": s.name, "activates_on": list(s.activates_on),
                 "open_obligations_matched": sorted(set(s.activates_on) & set(self.open_obligations))
                 or (["ANY"] if "ANY" in s.activates_on else [])}
                for s in self.eligible.values()]

    def as_dict(self) -> dict:
        return {"execution_id": self.execution_id, "tenant_id": self.tenant_id, "run_id": self.run_id,
                "transaction_id": self.transaction_id, "snapshot": self.snapshot, "principal": self.principal,
                "open_obligations": self.open_obligations, "eligible_skills": sorted(self.eligible),
                "active_skill_id": self.active_skill_id, "skill_activations": self.history,
                "allowed_tools_at_end": sorted(self.allowed)}
