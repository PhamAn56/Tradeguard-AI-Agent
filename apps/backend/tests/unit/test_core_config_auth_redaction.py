"""Unit tests for Task T1: runtime configs, redaction, and principal/auth helpers.

Covers AC-06, AC-08, AC-10.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

import pytest

from app.core.auth import AuthError, Principal, require_human, require_role, resolve_principal
from app.core.config import (
    ApprovalPolicyConfig,
    ConfigError,
    HarnessConfig,
    load_approval_policy,
    load_harness_config,
)
from app.core.paths import CONFIGS_DIR
from app.core.redaction import mask_account, redact_obj, redact_text


# ---------------------------------------------------------------------------
# AC-10: Fail-closed runtime config loading
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-10"])
def test_load_default_configs_succeeds(_ac):
    assert CONFIGS_DIR.is_dir()
    harness = load_harness_config()
    policy = load_approval_policy()

    assert isinstance(harness, HarnessConfig)
    assert harness.budget.max_steps == 12
    assert harness.budget.max_tool_calls == 20
    assert harness.budget.max_wall_time_sec == 60.0
    assert harness.budget.max_cost_usd == 0.50
    assert harness.budget.max_repeated_calls == 3
    assert harness.guardrails.block_memory_as_evidence is True
    assert set(harness.forbidden_actions) >= {
        "approve_payment",
        "transfer_money",
        "send_external_email",
        "modify_master_data",
        "approve_po_revision",
        "modify_rules",
    }

    assert isinstance(policy, ApprovalPolicyConfig)
    assert policy.auth_mode in {"demo", "strict"}
    assert set(policy.roles.keys()) >= {"ap", "finance_manager", "cfo", "controller"}
    assert policy.roles["ap"].can_approve is False
    assert policy.roles["controller"].can_approve is False
    assert policy.roles["controller"].can_confirm_trusted_data is True
    assert policy.roles["finance_manager"].max_single_approval_usd == 50000.0
    assert policy.roles["cfo"].can_step2 is True
    assert policy.two_level_approval.threshold_usd == 50000.0
    assert policy.fx_rates_to_usd["USD"] == 1.0


@pytest.mark.parametrize("_ac", ["AC-10"])
def test_missing_config_file_raises_config_error(_ac, tmp_path: Path):
    with pytest.raises(ConfigError):
        load_harness_config(tmp_path / "does-not-exist.json")
    with pytest.raises(ConfigError):
        load_approval_policy(tmp_path / "does-not-exist.json")


@pytest.mark.parametrize("_ac", ["AC-10"])
def test_invalid_json_and_utf8_and_non_finite_raise_config_error(_ac, tmp_path: Path):
    bad_json = tmp_path / "harness_bad.json"
    bad_json.write_text("{not-valid-json", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_harness_config(bad_json)

    bad_utf8 = tmp_path / "harness_utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    with pytest.raises(ConfigError):
        load_harness_config(bad_utf8)

    # NaN / Infinity must be rejected fail-closed
    raw = json.loads((CONFIGS_DIR / "approval_policy.json").read_text(encoding="utf-8"))
    nan_text = json.dumps(raw).replace("50000.0", "NaN", 1)
    nan_path = tmp_path / "policy_nan.json"
    nan_path.write_text(nan_text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_approval_policy(nan_path)

    inf_text = json.dumps(raw).replace("1.08", "Infinity", 1)
    inf_path = tmp_path / "policy_inf.json"
    inf_path.write_text(inf_text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_approval_policy(inf_path)


@pytest.mark.parametrize("_ac", ["AC-10"])
def test_missing_forbidden_action_and_disallowed_side_effect_fail_closed(_ac, tmp_path: Path):
    raw = json.loads((CONFIGS_DIR / "harness.json").read_text(encoding="utf-8"))
    raw["forbidden_actions"] = [a for a in raw["forbidden_actions"] if a != "transfer_money"]
    cfg_path = tmp_path / "harness_missing_action.json"
    cfg_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_harness_config(cfg_path)

    raw2 = json.loads((CONFIGS_DIR / "harness.json").read_text(encoding="utf-8"))
    raw2["tool_policies"]["allowed_side_effects_for_agent"] = ["read", "write"]
    cfg_path2 = tmp_path / "harness_write_se.json"
    cfg_path2.write_text(json.dumps(raw2), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_harness_config(cfg_path2)


@pytest.mark.parametrize("_ac", ["AC-10"])
def test_unknown_field_invalid_auth_mode_and_role_invariants_fail_closed(
    _ac, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    base = json.loads((CONFIGS_DIR / "approval_policy.json").read_text(encoding="utf-8"))

    extra = json.loads(json.dumps(base))
    extra["unexpected_extra_key"] = True
    p_extra = tmp_path / "policy_extra.json"
    p_extra.write_text(json.dumps(extra), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_approval_policy(p_extra)

    # ap cannot have step1/step2
    ap_step1 = json.loads(json.dumps(base))
    ap_step1["roles"]["ap"]["can_step1_above_limit"] = True
    p_ap = tmp_path / "policy_ap.json"
    p_ap.write_text(json.dumps(ap_step1), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_approval_policy(p_ap)

    # only controller can confirm trusted data
    cfo_trusted = json.loads(json.dumps(base))
    cfo_trusted["roles"]["cfo"]["can_confirm_trusted_data"] = True
    p_trusted = tmp_path / "policy_trusted.json"
    p_trusted.write_text(json.dumps(cfo_trusted), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_approval_policy(p_trusted)

    # step2_required_roles must have can_approve and can_step2
    bad_step2 = json.loads(json.dumps(base))
    bad_step2["two_level_approval"]["step2_required_roles"] = ["finance_manager"]
    p_step2 = tmp_path / "policy_step2.json"
    p_step2.write_text(json.dumps(bad_step2), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_approval_policy(p_step2)

    # Env override with invalid auth_mode must fail-closed, never fallback to demo
    monkeypatch.setenv("TG_AUTH_MODE", "anonymous")
    with pytest.raises(ConfigError):
        load_approval_policy()


# ---------------------------------------------------------------------------
# AC-08: Unified redaction for accounts, IBANs, API keys, tokens, secrets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-08"])
def test_mask_account_keeps_last_four_and_is_idempotent(_ac):
    assert mask_account("0011-2233-4455-8899") == "****8899"
    assert mask_account("****8899") == "****8899"
    assert mask_account("****") == "****"
    assert mask_account("DE89370400440532013000") == "****3000"
    assert mask_account("1234") == "****"
    assert mask_account("") == ""
    assert mask_account(None) is None


@pytest.mark.parametrize("_ac", ["AC-08"])
def test_redact_text_masks_iban_account_short_bearer_and_prefixed_secrets(_ac):
    raw_text = (
        "Wire to IBAN DE89 3704 0044 0532 0130 00 or account 12345678908899 "
        "with Authorization: Bearer tok1, access_token=abc999, "
        "client_secret=s3cr3tval, x_auth_token=xtok123 "
        "and api_key=sk-live-9876543210abcdef"
    )
    redacted = redact_text(raw_text)

    assert "DE89" not in redacted
    assert "013000" not in redacted
    assert "****3000" in redacted
    assert "12345678908899" not in redacted
    assert "****8899" in redacted
    assert "tok1" not in redacted
    assert "abc999" not in redacted
    assert "s3cr3tval" not in redacted
    assert "xtok123" not in redacted
    assert "sk-live-9876543210abcdef" not in redacted
    assert "Bearer [REDACTED]" in redacted
    assert "access_token=[REDACTED]" in redacted
    assert "client_secret=[REDACTED]" in redacted
    assert "x_auth_token=[REDACTED]" in redacted
    # Idempotent text redaction
    assert redact_text(redacted) == redacted


@pytest.mark.parametrize("_ac", ["AC-08"])
def test_redact_obj_handles_nested_v1_fields_preserves_counters_and_is_idempotent(_ac):
    payload = {
        "context_hash": "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90",
        "tokens_used": 450,
        "payment_instruction": {
            "account_number": {"value": "0011223344558899", "evidence": "acct 0011223344558899"},
            "iban": "GB29NWBK60161331926819",
        },
        "headers": {
            "Authorization": "Bearer super-secret-jwt-token",
            "X-Auth-Token": "tok-123456",
        },
        "api_key": "sk-test-secretvalue123",
        "notes": ["Sent secret=my_password_999 to bank account 998877665544"],
    }
    redacted = redact_obj(payload)
    redacted_twice = redact_obj(redacted)

    assert redacted["context_hash"] == payload["context_hash"]
    assert redacted["tokens_used"] == 450
    assert redacted["payment_instruction"]["account_number"]["value"] == "****8899"
    assert "0011223344558899" not in redacted["payment_instruction"]["account_number"]["evidence"]
    assert redacted["payment_instruction"]["iban"] == "****6819"
    assert redacted["headers"]["Authorization"] == "[REDACTED]"
    assert redacted["headers"]["X-Auth-Token"] == "[REDACTED]"
    assert redacted["api_key"] == "[REDACTED]"
    assert "my_password_999" not in redacted["notes"][0]
    assert "998877665544" not in redacted["notes"][0]
    assert "****5544" in redacted["notes"][0]
    assert "[REDACTED]" in redacted["notes"][0]

    # Idempotency: double redaction must preserve ****8899 and match single redaction
    assert redacted_twice == redacted
    assert redacted_twice["payment_instruction"]["account_number"]["value"] == "****8899"


# ---------------------------------------------------------------------------
# AC-06: Principal resolution, strict token auth, demo mode, agent blocking
# ---------------------------------------------------------------------------


def _strict_policy(monkeypatch: pytest.MonkeyPatch) -> ApprovalPolicyConfig:
    monkeypatch.setenv("TG_AUTH_MODE", "strict")
    return load_approval_policy()


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_agent_principal_blocked_in_demo_and_requires_valid_tenant_token_in_strict(
    _ac, monkeypatch: pytest.MonkeyPatch
):
    demo_policy = load_approval_policy()
    p_demo = resolve_principal(
        demo_policy, tenant_id="t-harbourline", x_principal_type="agent", x_role="cfo"
    )
    assert p_demo.principal_type == "agent"
    with pytest.raises(AuthError) as exc_demo:
        require_human(p_demo)
    assert exc_demo.value.status_code == 403

    tokens = {
        "tok-agent-1": {
            "principal_id": "agent.investigator",
            "principal_type": "agent",
            "tenant_id": "t-harbourline",
        }
    }
    monkeypatch.setenv("TG_AUTH_TOKENS_JSON", json.dumps(tokens))
    strict_policy = _strict_policy(monkeypatch)

    # Strict mode: agent header WITHOUT token must be rejected 403 before agent branch
    with pytest.raises(AuthError) as exc_no_tok:
        resolve_principal(strict_policy, tenant_id="t-harbourline", x_principal_type="agent")
    assert exc_no_tok.value.status_code == 403
    assert exc_no_tok.value.code == "missing_token"

    # Strict mode: agent token with wrong tenant must be rejected 403
    with pytest.raises(AuthError) as exc_cross:
        resolve_principal(
            strict_policy,
            tenant_id="t-other",
            x_principal_type="agent",
            x_auth_token="tok-agent-1",
        )
    assert exc_cross.value.status_code == 403
    assert exc_cross.value.code == "tenant_mismatch"

    # Strict mode: valid agent token + matching tenant resolves to agent, still blocked by require_role
    p_strict = resolve_principal(
        strict_policy,
        tenant_id="t-harbourline",
        x_principal_type="agent",
        x_auth_token="tok-agent-1",
    )
    assert p_strict.principal_type == "agent"
    with pytest.raises(AuthError) as exc_strict:
        require_role(p_strict, {"cfo"})
    assert exc_strict.value.status_code == 403


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_strict_mode_validates_token_tenant_role_non_ascii_and_fail_closed_metadata(
    _ac, monkeypatch: pytest.MonkeyPatch
):
    tokens = {
        "tok-cfo-secret": {
            "principal_id": "CFO.Alice",
            "role": "cfo",
            "tenant_id": "t-harbourline",
        },
        "tok-bad-ptype": {
            "principal_id": "weird.user",
            "principal_type": "superuser",
            "role": "cfo",
            "tenant_id": "t-harbourline",
        },
        "tok-no-role": {
            "principal_id": "norole.user",
            "tenant_id": "t-harbourline",
        },
    }
    monkeypatch.setenv("TG_AUTH_TOKENS_JSON", json.dumps(tokens))
    policy = _strict_policy(monkeypatch)

    # Missing token -> 403
    with pytest.raises(AuthError) as e_missing:
        resolve_principal(policy, tenant_id="t-harbourline", x_role="cfo")
    assert e_missing.value.status_code == 403

    # Wrong token -> 403
    with pytest.raises(AuthError) as e_wrong:
        resolve_principal(
            policy, tenant_id="t-harbourline", x_role="cfo", x_auth_token="wrong-tok"
        )
    assert e_wrong.value.status_code == 403

    # Non-ASCII token -> AuthError 403 (must not raise TypeError)
    with pytest.raises(AuthError) as e_non_ascii:
        resolve_principal(
            policy, tenant_id="t-harbourline", x_role="cfo", x_auth_token="mật-khẩu-không-hợp-lệ"
        )
    assert e_non_ascii.value.status_code == 403
    assert e_non_ascii.value.code == "invalid_token"

    # Unknown principal_type in token metadata -> 403
    with pytest.raises(AuthError) as e_ptype:
        resolve_principal(
            policy, tenant_id="t-harbourline", x_role="cfo", x_auth_token="tok-bad-ptype"
        )
    assert e_ptype.value.status_code == 403
    assert e_ptype.value.code == "invalid_token_principal_type"

    # Human token missing role -> 403 fail-closed (must not trust X-Role header)
    with pytest.raises(AuthError) as e_no_role:
        resolve_principal(
            policy, tenant_id="t-harbourline", x_role="cfo", x_auth_token="tok-no-role"
        )
    assert e_no_role.value.status_code == 403
    assert e_no_role.value.code == "invalid_token_role"

    # Missing X-Role in strict mode -> 403
    with pytest.raises(AuthError) as e_role:
        resolve_principal(policy, tenant_id="t-harbourline", x_auth_token="tok-cfo-secret")
    assert e_role.value.status_code == 403

    # Cross-tenant mismatch -> 403
    with pytest.raises(AuthError) as e_tenant:
        resolve_principal(
            policy, tenant_id="t-other", x_role="cfo", x_auth_token="tok-cfo-secret"
        )
    assert e_tenant.value.status_code == 403

    # Spoofed role mismatch -> 403
    with pytest.raises(AuthError) as e_spoof:
        resolve_principal(
            policy, tenant_id="t-harbourline", x_role="controller", x_auth_token="tok-cfo-secret"
        )
    assert e_spoof.value.status_code == 403

    # Valid Bearer token -> actor_id comes from token principal_id, NOT reviewer input
    with mock.patch(
        "app.core.auth.hmac.compare_digest", wraps=__import__("hmac").compare_digest
    ) as spy:
        principal = resolve_principal(
            policy,
            tenant_id="t-harbourline",
            x_role="cfo",
            authorization="Bearer tok-cfo-secret",
            reviewer="spoofed-reviewer",
        )
        assert spy.called
    assert isinstance(principal, Principal)
    assert principal.principal_type == "human"
    assert principal.role == "cfo"
    assert principal.actor_id == "cfo.alice"
    assert principal.legacy_bypass is False


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_demo_mode_enforces_role_when_header_present_and_allows_legacy_bypass(_ac):
    policy = load_approval_policy()
    assert policy.auth_mode == "demo"

    # Legacy V1 call without X-Role and X-Principal-Type -> legacy_bypass=True
    p_legacy = resolve_principal(policy, tenant_id="t-harbourline", reviewer="Alice")
    assert p_legacy.legacy_bypass is True
    assert p_legacy.principal_type == "human"
    require_role(p_legacy, {"cfo"})  # allowed in demo_legacy_bypass

    # Demo call with X-Role -> enforces RBAC and normalizes actor_id
    p_ap = resolve_principal(
        policy, tenant_id="t-harbourline", x_role="ap", reviewer="  Bob.AP  "
    )
    assert p_ap.legacy_bypass is False
    assert p_ap.role == "ap"
    assert p_ap.actor_id == "bob.ap"
    with pytest.raises(AuthError) as e_rbac:
        require_role(p_ap, {"finance_manager", "cfo"})
    assert e_rbac.value.status_code == 403
