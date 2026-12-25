"""R27-04 — Static Architecture Boundary Audit (full AST: Import, ImportFrom, nested & relative).

Static Audit Limitations (explicitly documented):
    This audit walks Python ASTs for ``ast.Import`` and ``ast.ImportFrom`` nodes
    at any nesting depth (top-level, inside functions/methods, classes, or
    conditional branches) and resolves relative imports against each module's
    package path. However, static AST inspection CANNOT detect dynamic imports
    performed via ``importlib.import_module()``, ``__import__()``, ``exec()``,
    or runtime attribute/module monkeypatching. Those remain governed by code
    review and runtime integration tests.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2] / "app"

BOUNDARY_RULES: list[tuple[str, set[str]]] = [
    ("schemas", {"harness", "policies", "agents", "services", "repositories", "api"}),
    ("core", {"harness", "policies", "agents", "services", "repositories", "api"}),
    ("engines", {"agents", "harness", "policies", "services", "repositories", "api"}),
    ("policies", {"anthropic_provider", "agent_loop", "providers", "runtime"}),
    ("domain", {"repositories"}),
]


def _resolve_relative_parts(module_parts: list[str], level: int, module: str | None) -> list[str]:
    """Resolve a relative import (level >= 1) from a file whose dotted path is ``module_parts``."""
    # For a regular file app/domain/transaction.py, module_parts = ["app", "domain", "transaction"].
    # level=1 refers to the containing package ["app", "domain"] (drop 1 element).
    # For __init__.py, module_parts is ["app", "domain", "__init__"], and level=1 also drops 1 element.
    base = module_parts[:-level] if level <= len(module_parts) else []
    if module:
        return base + module.split(".")
    return base


def find_boundary_violations_in_source(
    source: str,
    rel_module_path: str,
    forbidden: set[str],
) -> list[str]:
    """Return human-readable violation strings for a single Python source file."""
    tree = ast.parse(source, filename=rel_module_path)
    mod_parts = rel_module_path[:-3].replace("\\", "/").split("/")
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "app" and (set(parts[1:]) & forbidden):
                    violations.append(f"{rel_module_path}:{node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                target = _resolve_relative_parts(mod_parts, node.level, node.module)
                if target and target[0] == "app":
                    for alias in node.names:
                        full = target + [alias.name]
                        if set(full[1:]) & forbidden:
                            dots = "." * node.level
                            mod_str = node.module or ""
                            violations.append(
                                f"{rel_module_path}:{node.lineno}: from {dots}{mod_str} import {alias.name}"
                            )
            elif node.module and node.module.startswith("app."):
                parts = node.module.split(".")
                for alias in node.names:
                    full = parts + [alias.name]
                    if set(full[1:]) & forbidden:
                        violations.append(
                            f"{rel_module_path}:{node.lineno}: from {node.module} import {alias.name}"
                        )
    return violations


def audit_all_boundaries(app_dir: Path = APP_DIR) -> list[str]:
    violations: list[str] = []
    root = app_dir.parent
    for pkg, forbidden in BOUNDARY_RULES:
        pkg_dir = app_dir / pkg
        if not pkg_dir.exists():
            continue
        for dp, dns, fns in os.walk(pkg_dir):
            dns[:] = [d for d in dns if d != "__pycache__"]
            for fn in sorted(fns):
                if not fn.endswith(".py"):
                    continue
                full_path = Path(dp) / fn
                rel_path = os.path.relpath(full_path, root)
                src = full_path.read_text(encoding="utf-8")
                violations.extend(find_boundary_violations_in_source(src, rel_path, forbidden))
    return violations


def test_architecture_boundaries_clean():
    violations = audit_all_boundaries()
    assert violations == [], "Architecture boundary violations detected:\n" + "\n".join(violations)


def test_boundary_checker_catches_import_nested_and_relative():
    # 1. Nested `import app.repositories.store` inside a function
    src_nested = "def f():\n    import app.repositories.store\n"
    v1 = find_boundary_violations_in_source(src_nested, "app/domain/sample.py", {"repositories"})
    assert len(v1) == 1 and "import app.repositories.store" in v1[0]

    # 2. Relative `from ..repositories import store`
    src_rel = "from ..repositories import store\n"
    v2 = find_boundary_violations_in_source(src_rel, "app/domain/sample.py", {"repositories"})
    assert len(v2) == 1 and "from ..repositories import store" in v2[0]

    # 3. Relative `from ..agents.providers import anthropic_provider` inside policies
    src_pol = "def g():\n    from ..agents.providers import anthropic_provider\n"
    v3 = find_boundary_violations_in_source(
        src_pol, "app/policies/sample.py", {"anthropic_provider", "providers"}
    )
    assert len(v3) == 1 and "anthropic_provider" in v3[0]

    # 4. Allowed import passes cleanly
    src_ok = "from app.domain.transaction import VerificationSnapshot\n"
    assert find_boundary_violations_in_source(src_ok, "app/policies/sample.py", {"anthropic_provider"}) == []
