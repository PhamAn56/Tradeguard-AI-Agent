"""Tool permission policy enforcing Financial Safety Invariants for Agent vs Human principals."""

from __future__ import annotations

from app.core.config import REQUIRED_FORBIDDEN_ACTIONS, HarnessConfig
from app.harness.protocols import PermissionDeniedError, ToolSpec


class ToolPermissionPolicy:
    """Enforces principal-scoped tool permissions and blocks forbidden financial actions."""

    def __init__(self, config: HarnessConfig) -> None:
        self.config = config
        self._forbidden_actions: frozenset[str] = frozenset(
            a.strip().lower() for a in config.forbidden_actions
        ) | REQUIRED_FORBIDDEN_ACTIONS
        self._allowed_principals: frozenset[str] = frozenset(
            p.strip().lower() for p in config.tool_policies.allowed_principals
        )
        self._allowed_agent_side_effects: frozenset[str] = frozenset(
            s.strip().lower() for s in config.tool_policies.allowed_side_effects_for_agent
        )

    def check(self, tool: ToolSpec, *, principal_type: str = "agent") -> None:
        """Validate whether principal_type may invoke tool; raise PermissionDeniedError if denied."""
        p_type = (principal_type or "").strip().lower()
        if p_type not in self._allowed_principals:
            raise PermissionDeniedError(
                "invalid_principal",
                f"Principal type '{principal_type}' is not allowed to invoke tools",
                detail={"principal_type": principal_type, "tool": tool.name},
            )

        tool_name = (tool.name or "").strip().lower()
        action_cat = (tool.action_category or "").strip().lower()
        side_effect = (tool.side_effect or "").strip().lower()

        if p_type == "agent":
            if action_cat in self._forbidden_actions or tool_name in self._forbidden_actions:
                raise PermissionDeniedError(
                    "forbidden_action",
                    f"Agent principal is forbidden from executing '{action_cat or tool_name}'",
                    detail={
                        "principal_type": p_type,
                        "tool": tool.name,
                        "action_category": tool.action_category,
                    },
                )
            if side_effect not in self._allowed_agent_side_effects:
                raise PermissionDeniedError(
                    "forbidden_side_effect",
                    f"Agent principal is not permitted side_effect '{tool.side_effect}'",
                    detail={
                        "principal_type": p_type,
                        "tool": tool.name,
                        "side_effect": tool.side_effect,
                    },
                )

    def is_allowed(self, tool: ToolSpec, *, principal_type: str = "agent") -> bool:
        """Return True if principal_type is permitted to invoke tool, else False."""
        try:
            self.check(tool, principal_type=principal_type)
            return True
        except PermissionDeniedError:
            return False
