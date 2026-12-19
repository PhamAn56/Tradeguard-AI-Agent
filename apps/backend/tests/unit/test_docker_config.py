"""Unit tests verifying Docker packaging and environment config for Scope S2."""

from __future__ import annotations

import re
from pathlib import Path

from app.core.paths import REPO_ROOT

DOCKERFILE_PATH = REPO_ROOT / "infrastructure" / "docker" / "Dockerfile"
COMPOSE_PATH = REPO_ROOT / "infrastructure" / "docker" / "docker-compose.yml"
ENV_EXAMPLE_PATH = REPO_ROOT / ".env.example"


def _extract_app_environment_lines(compose_text: str) -> list[str]:
    """Extract indented lines under services.app.environment in docker-compose.yml."""
    lines = compose_text.splitlines()
    in_app = False
    in_env = False
    env_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        indent = len(line) - len(line.lstrip(" "))
        if indent == 2 and stripped == "app:":
            in_app = True
            in_env = False
            continue
        if in_app and indent <= 2:
            in_app = False
            in_env = False
            continue
        if in_app and indent == 4 and stripped == "environment:":
            in_env = True
            continue
        if in_env:
            if indent <= 4:
                in_env = False
                continue
            env_lines.append(stripped)

    return env_lines


def test_dockerfile_copies_required_s2_directories() -> None:
    content = DOCKERFILE_PATH.read_text(encoding="utf-8")
    copy_lines = {
        " ".join(line.strip().split())
        for line in content.splitlines()
        if line.strip().startswith("COPY ")
    }

    expected_copies = {
        "COPY configs ./configs",
        "COPY apps/backend ./apps/backend",
        "COPY apps/frontend/static ./apps/frontend/static",
        "COPY datasets/synthetic ./datasets/synthetic",
    }
    missing = expected_copies - copy_lines
    assert not missing, f"Dockerfile missing required COPY instructions: {sorted(missing)}"


def test_docker_compose_passes_s2_auth_env_vars() -> None:
    content = COMPOSE_PATH.read_text(encoding="utf-8")
    env_lines = _extract_app_environment_lines(content)

    assert "TG_AUTH_MODE: ${TG_AUTH_MODE:-demo}" in env_lines, (
        "services.app.environment must pass TG_AUTH_MODE defaulting to demo"
    )
    assert any(
        line.startswith("TG_AUTH_TOKENS_JSON:") and "TG_AUTH_TOKENS_JSON" in line
        for line in env_lines
    ), "services.app.environment must pass TG_AUTH_TOKENS_JSON"


def test_env_example_declares_s2_auth_vars_without_secrets() -> None:
    content = ENV_EXAMPLE_PATH.read_text(encoding="utf-8")
    lines = [line.strip() for line in content.splitlines() if line.strip()]

    assert "TG_AUTH_MODE=demo" in lines, ".env.example must declare TG_AUTH_MODE=demo"

    token_lines = [line for line in lines if "TG_AUTH_TOKENS_JSON=" in line]
    assert token_lines, ".env.example must declare TG_AUTH_TOKENS_JSON="

    for line in token_lines:
        _, _, value = line.partition("TG_AUTH_TOKENS_JSON=")
        assert value.strip() == "", (
            f".env.example must not include a real secret in TG_AUTH_TOKENS_JSON: {line!r}"
        )
        assert re.match(r"^#?\s*TG_AUTH_TOKENS_JSON=$", line), (
            f"Unexpected TG_AUTH_TOKENS_JSON declaration format: {line!r}"
        )
