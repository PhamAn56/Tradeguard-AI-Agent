"""Fail-closed runtime configuration loader for TradeGuard AI (Scope S2)."""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.core.paths import CONFIGS_DIR

REQUIRED_FORBIDDEN_ACTIONS = frozenset(
    {
        "approve_payment",
        "transfer_money",
        "send_external_email",
        "modify_master_data",
        "approve_po_revision",
        "modify_rules",
    }
)
REQUIRED_UNTRUSTED_SOURCES = frozenset({"document", "email", "experience_memory"})
REQUIRED_ROLES = frozenset({"ap", "finance_manager", "cfo", "controller"})

_STRICT_MODEL_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)


class ConfigError(RuntimeError):
    """Raised when runtime configuration is missing, unreadable, or invalid (fail-closed)."""


class BudgetConfig(BaseModel):
    model_config = _STRICT_MODEL_CONFIG

    max_steps: int = Field(gt=0)
    max_tool_calls: int = Field(gt=0)
    max_wall_time_sec: float = Field(gt=0)
    max_cost_usd: float = Field(gt=0)
    max_tokens: int = Field(gt=0)
    max_repeated_calls: int = Field(gt=0)


class ToolPoliciesConfig(BaseModel):
    model_config = _STRICT_MODEL_CONFIG

    allowed_principals: list[Literal["agent", "human"]] = Field(min_length=1)
    allowed_side_effects_for_agent: list[Literal["none", "read", "draft"]] = Field(min_length=1)
    default_timeout_sec: float = Field(gt=0)


class GuardrailsConfig(BaseModel):
    model_config = _STRICT_MODEL_CONFIG

    untrusted_sources: list[str] = Field(min_length=1)
    block_memory_as_evidence: Literal[True]
    prompt_injection_patterns: list[str] = Field(min_length=1)

    @field_validator("untrusted_sources")
    @classmethod
    def _check_untrusted_sources(cls, v: list[str]) -> list[str]:
        missing = REQUIRED_UNTRUSTED_SOURCES - set(v)
        if missing:
            raise ValueError(f"Missing required untrusted_sources: {sorted(missing)}")
        return v

    @field_validator("prompt_injection_patterns")
    @classmethod
    def _check_regex_patterns(cls, v: list[str]) -> list[str]:
        for pattern in v:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"Invalid prompt injection regex '{pattern}': {exc}") from exc
        return v


class HarnessConfig(BaseModel):
    model_config = _STRICT_MODEL_CONFIG

    schema_version: Literal["2.0"]
    budget: BudgetConfig
    forbidden_actions: list[str] = Field(min_length=len(REQUIRED_FORBIDDEN_ACTIONS))
    tool_policies: ToolPoliciesConfig
    guardrails: GuardrailsConfig

    @field_validator("forbidden_actions")
    @classmethod
    def _check_forbidden_actions(cls, v: list[str]) -> list[str]:
        missing = REQUIRED_FORBIDDEN_ACTIONS - set(v)
        if missing:
            raise ValueError(f"Missing mandatory forbidden_actions: {sorted(missing)}")
        return v


class RolePolicy(BaseModel):
    model_config = _STRICT_MODEL_CONFIG

    label_en: str = Field(min_length=1)
    label_vi: str = Field(min_length=1)
    can_approve: bool
    max_single_approval_usd: Optional[float] = Field(default=None, ge=0)
    can_step1_above_limit: bool
    can_step2: bool
    can_confirm_trusted_data: bool
    can_feedback: bool
    can_request_fix: bool
    can_reject: bool
    can_manage_tasks: bool
    can_waive: bool = False


class WaiverPolicyConfig(BaseModel):
    """S2-04 waiver: separate from approval, bound to snapshot, expires."""

    model_config = _STRICT_MODEL_CONFIG

    # V1 rule codes whose catalog closure includes W (S4 catalog: RULE-004/013/015/019).
    # ponytail: mirrored here until S4 catalog lands on main; then read WAIVABLE_RULES via V1_TO_RULE.
    waivable_rule_ids: list[str] = Field(default_factory=lambda: ["DOC-011", "SHP-002", "SHP-004", "SHP-011"])
    max_days: int = Field(default=30, ge=1, le=365)


class TwoLevelApprovalConfig(BaseModel):
    model_config = _STRICT_MODEL_CONFIG

    threshold_usd: float = Field(gt=0)
    step2_required_roles: list[str] = Field(min_length=1)
    require_distinct_actor: bool = True
    unknown_currency_requires_two_level: bool = True


class ApprovalPolicyConfig(BaseModel):
    model_config = _STRICT_MODEL_CONFIG

    schema_version: Literal["2.0"]
    auth_mode: Literal["demo", "strict"]
    strict_tokens_env: str = Field(min_length=1)
    roles: dict[str, RolePolicy]
    two_level_approval: TwoLevelApprovalConfig
    fx_rates_to_usd: dict[str, float]
    waiver: WaiverPolicyConfig = Field(default_factory=WaiverPolicyConfig)

    @field_validator("fx_rates_to_usd")
    @classmethod
    def _check_fx_rates(cls, v: dict[str, float]) -> dict[str, float]:
        if "USD" not in v:
            raise ValueError("fx_rates_to_usd must include 'USD'")
        for ccy, rate in v.items():
            if not ccy or ccy != ccy.upper():
                raise ValueError(f"Currency code must be uppercase: '{ccy}'")
            if not math.isfinite(rate) or rate <= 0:
                raise ValueError(f"FX rate for '{ccy}' must be finite and > 0")
        return v

    @model_validator(mode="after")
    def _check_roles_and_invariants(self) -> ApprovalPolicyConfig:
        missing = REQUIRED_ROLES - set(self.roles.keys())
        if missing:
            raise ValueError(f"Missing required roles: {sorted(missing)}")

        for non_approver in ("ap", "controller"):
            rp = self.roles[non_approver]
            if rp.can_approve or rp.can_step1_above_limit or rp.can_step2:
                raise ValueError(
                    f"Role '{non_approver}' must not have approval or step1/step2 privileges"
                )

        for role_name, rp in self.roles.items():
            if role_name != "controller" and rp.can_confirm_trusted_data:
                raise ValueError(
                    f"Only 'controller' may have can_confirm_trusted_data=True (got '{role_name}')"
                )

        for role_name, rp in self.roles.items():
            if rp.can_waive and (rp.can_approve or rp.can_step1_above_limit or rp.can_step2):
                raise ValueError(f"Role '{role_name}' cannot both waive and approve (separation of duties)")

        for step2_role in self.two_level_approval.step2_required_roles:
            if step2_role not in self.roles:
                raise ValueError(f"Unknown step2_required_roles entry: '{step2_role}'")
            rp = self.roles[step2_role]
            if not (rp.can_approve and rp.can_step2):
                raise ValueError(
                    f"step2_required_roles entry '{step2_role}' must have can_approve=True and can_step2=True"
                )

        return self


def _reject_non_finite_json(value: str) -> None:
    raise ValueError(f"Non-finite JSON constant not allowed: {value}")


def _resolve_config_path(filename: str, path: Optional[Path | str]) -> Path:
    if path is not None:
        return Path(path)
    env_dir = os.environ.get("TG_CONFIGS_DIR")
    base_dir = Path(env_dir) if env_dir else CONFIGS_DIR
    return base_dir / filename


def _read_json_file(cfg_path: Path) -> dict:
    if not cfg_path.is_file():
        raise ConfigError(f"Required config file not found: {cfg_path}")
    try:
        raw = json.loads(
            cfg_path.read_text(encoding="utf-8"),
            parse_constant=_reject_non_finite_json,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ConfigError(f"Failed to parse config file '{cfg_path}': {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"Config file '{cfg_path}' must contain a JSON object")
    return raw


def load_harness_config(path: Optional[Path | str] = None) -> HarnessConfig:
    cfg_path = _resolve_config_path("harness.json", path)
    raw = _read_json_file(cfg_path)
    try:
        return HarnessConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"Invalid harness config '{cfg_path}': {exc}") from exc


def load_approval_policy(path: Optional[Path | str] = None) -> ApprovalPolicyConfig:
    cfg_path = _resolve_config_path("approval_policy.json", path)
    raw = _read_json_file(cfg_path)
    env_auth_mode = os.environ.get("TG_AUTH_MODE")
    if env_auth_mode is not None and env_auth_mode.strip() != "":
        raw["auth_mode"] = env_auth_mode.strip()
    try:
        return ApprovalPolicyConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"Invalid approval policy config '{cfg_path}': {exc}") from exc
