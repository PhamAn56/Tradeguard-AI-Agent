"""Repository paths, overridable by environment variables (Docker sets them)."""

import os
from pathlib import Path

REPO_ROOT = Path(os.environ.get("TG_REPO_ROOT") or Path(__file__).resolve().parents[4])
SYNTHETIC_DIR = Path(os.environ.get("TG_FIXTURES_DIR") or REPO_ROOT / "datasets" / "synthetic")
MASTER_DIR = Path(os.environ.get("TG_MASTER_DIR") or SYNTHETIC_DIR / "master")
STATIC_DIR = Path(os.environ.get("TG_STATIC_DIR") or REPO_ROOT / "apps" / "frontend" / "static")
EVAL_DATA_DIR = REPO_ROOT / "datasets" / "evaluation" / "v1"
CONFIGS_DIR = Path(os.environ.get("TG_CONFIGS_DIR") or REPO_ROOT / "configs")
