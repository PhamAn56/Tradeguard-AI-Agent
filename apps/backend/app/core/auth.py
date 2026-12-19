"""Principal resolution and RBAC helpers (strict token mode + demo compatibility mode)."""

from __future__ import annotations

import hmac
import json
import os
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from app.core.config import ApprovalPolicyConfig


class AuthError(Exception):
    """Authentication or authorization failure (default HTTP 403)."""

    def __init__(self, code: str, message: str, status_code: int = 403) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class Principal:
    principal_type: str  # "human" | "agent"
    role: Optional[str]  # "ap" | "finance_manager" | "cfo" | "controller" | None
    actor_id: str
    tenant_id: str
    auth_mode: str  # "demo" | "strict"
    legacy_bypass: bool = False


def _extract_token(x_auth_token: Optional[str], authorization: Optional[str]) -> Optional[str]:
    if x_auth_token and x_auth_token.strip():
        return x_auth_token.strip()
    if authorization and authorization.strip():
        parts = authorization.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    return None


def _load_tokens_map(
    policy: ApprovalPolicyConfig, tokens_map: Optional[dict[str, dict[str, Any]]]
) -> dict[str, dict[str, Any]]:
    if tokens_map is not None:
        return tokens_map
    raw_env = os.environ.get(policy.strict_tokens_env, "")
    if not raw_env.strip():
        raise AuthError(
            "auth_tokens_unconfigured",
            f"Strict auth requires '{policy.strict_tokens_env}' to be configured",
            403,
        )
    try:
        parsed = json.loads(raw_env)
    except json.JSONDecodeError as exc:
        raise AuthError(
            "auth_tokens_invalid",
            f"Invalid JSON in '{policy.strict_tokens_env}'",
            403,
        ) from exc
    if not isinstance(parsed, dict):
        raise AuthError(
            "auth_tokens_invalid",
            f"'{policy.strict_tokens_env}' must be a JSON object mapping tokens to metadata",
            403,
        )
    return parsed


def _match_token_constant_time(
    provided: str, tokens_map: dict[str, dict[str, Any]]
) -> Optional[dict[str, Any]]:
    provided_bytes = provided.encode("utf-8")
    matched: Optional[dict[str, Any]] = None
    for candidate, meta in tokens_map.items():
        if isinstance(candidate, str) and hmac.compare_digest(
            provided_bytes, candidate.encode("utf-8")
        ):
            if isinstance(meta, dict):
                matched = meta
    return matched


def resolve_principal(
    policy: ApprovalPolicyConfig,
    *,
    tenant_id: str,
    x_principal_type: Optional[str] = None,
    x_role: Optional[str] = None,
    x_auth_token: Optional[str] = None,
    authorization: Optional[str] = None,
    reviewer: Optional[str] = None,
    tokens_map: Optional[dict[str, dict[str, Any]]] = None,
    require_role_header: bool = True,
) -> Principal:
    """Resolve caller principal under policy.auth_mode ('strict' or 'demo')."""
    p_type = (x_principal_type or "").strip().lower()
    role_hdr = (x_role or "").strip().lower()
    clean_tenant = (tenant_id or "").strip()

    if p_type and p_type not in {"human", "agent"}:
        raise AuthError("invalid_principal_type", f"Unsupported principal type '{p_type}'", 403)

    if policy.auth_mode == "strict":
        token = _extract_token(x_auth_token, authorization)
        if not token:
            raise AuthError("missing_token", "Authentication token is required in strict mode", 403)
        loaded_tokens = _load_tokens_map(policy, tokens_map)
        meta = _match_token_constant_time(token, loaded_tokens)
        if meta is None:
            raise AuthError("invalid_token", "Invalid authentication token", 403)

        token_tenant = str(meta.get("tenant_id") or "").strip()
        if not token_tenant or token_tenant != clean_tenant:
            raise AuthError("tenant_mismatch", "Token is not authorized for this tenant", 403)

        token_ptype = str(meta.get("principal_type") or "human").strip().lower()
        if token_ptype not in {"human", "agent"}:
            raise AuthError(
                "invalid_token_principal_type",
                f"Unsupported token principal_type '{token_ptype}'",
                403,
            )

        actor_id = str(meta.get("principal_id") or "").strip().lower()
        if not actor_id:
            raise AuthError("invalid_token_principal", "Token metadata missing principal_id", 403)

        if token_ptype == "agent" or p_type == "agent":
            return Principal(
                principal_type="agent",
                role=None,
                actor_id=actor_id,
                tenant_id=clean_tenant,
                auth_mode="strict",
                legacy_bypass=False,
            )

        token_role = str(meta.get("role") or "").strip().lower()
        if token_role not in policy.roles:
            raise AuthError(
                "invalid_token_role",
                f"Token role '{token_role}' is missing or not permitted",
                403,
            )
        if require_role_header and not role_hdr:
            raise AuthError("missing_role", "X-Role header is required in strict mode", 403)
        if role_hdr:
            if role_hdr not in policy.roles:
                raise AuthError("invalid_role", f"Unknown role '{role_hdr}'", 403)
            if role_hdr != token_role:
                raise AuthError(
                    "role_mismatch",
                    f"Header role '{role_hdr}' does not match token role '{token_role}'",
                    403,
                )

        return Principal(
            principal_type="human",
            role=token_role,
            actor_id=actor_id,
            tenant_id=clean_tenant,
            auth_mode="strict",
            legacy_bypass=False,
        )

    # Demo mode
    if p_type == "agent":
        return Principal(
            principal_type="agent",
            role=None,
            actor_id="agent",
            tenant_id=clean_tenant,
            auth_mode="demo",
            legacy_bypass=False,
        )

    if not role_hdr and not p_type:
        actor = (reviewer or "").strip().lower() or "legacy-reviewer"
        return Principal(
            principal_type="human",
            role=None,
            actor_id=actor,
            tenant_id=clean_tenant,
            auth_mode="demo",
            legacy_bypass=True,
        )

    if role_hdr not in policy.roles:
        raise AuthError("invalid_role", f"Unknown or missing role '{role_hdr}'", 403)

    return Principal(
        principal_type="human",
        role=role_hdr,
        actor_id=(reviewer or "").strip().lower(),
        tenant_id=clean_tenant,
        auth_mode="demo",
        legacy_bypass=False,
    )


def require_human(principal: Principal) -> None:
    """Block any non-human principal (e.g., AI Agent) from human control actions."""
    if principal.principal_type != "human":
        raise AuthError(
            "agent_forbidden",
            "AI Agent principal is forbidden from performing human control actions",
            403,
        )


def require_role(principal: Principal, allowed_roles: Iterable[str]) -> None:
    """Enforce human principal and role membership (respecting demo_legacy_bypass)."""
    require_human(principal)
    if principal.legacy_bypass:
        return
    allowed = {r.strip().lower() for r in allowed_roles}
    if principal.role not in allowed:
        raise AuthError(
            "insufficient_role",
            f"Role '{principal.role}' is not permitted; required one of {sorted(allowed)}",
            403,
        )
