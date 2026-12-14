# Repository Migration Report (V1 → Agent V2 Skeleton)

- **Baseline Branch**: `origin/main` (commit `6ddf323`, merged `PR #1: feature/core-end-to-end-mvp` at `1de8092`)
- **Refactoring Branch**: `refactor/agent-v2-architecture`
- **Strategy**: Minimal additive scaffolding (20 primary V2 directories) — zero moves or deletions of working V1 code, zero import breakages.

## File Relocations

No existing V1 Python, frontend, dataset, or infrastructure files were moved or deleted. Preserving V1 paths guarantees that `python -m app serve --seed`, `python -m app benchmark --split dev`, `pytest`, `infrastructure/docker/docker-compose.yml`, and `.github/workflows/backend-ci.yml` continue to run without regression.

## V1 → V2 Architectural Mapping (Planned Future Migration)

| Existing V1 Path (Preserved) | Intended V2 Architectural Home | Reason for Preservation Now |
| :--- | :--- | :--- |
| `apps/backend/app/agents/orchestrator/graph.py` | `evaluation/baselines/v1_workflow/` (reference) + `app/harness/` & `app/agents/runtime/` (V2) | Keeps V1 CLI/API/tests runnable as reproducible V1 baseline. |
| `apps/backend/app/agents/tools/registry.py` | `app/tools/registry/` + `app/harness/` | Imported directly by V1 `graph.py` and `test_engine.py`. |
| `apps/backend/app/agents/resolution_agent/resolution.py` | `app/skills/exception_resolution/` + `app/tools/registry/` | Imported directly by V1 `web.py` and `review.py`. |
| `apps/backend/app/schemas/transaction.py` | `app/domain/` (entities) + `app/schemas/` (I/O contracts) | Imported across all V1 engines, services, and unit/smoke tests. |
| `apps/backend/app/engines/` | Preserved in `app/engines/` (invoked via `app/tools/registry/` and `app/policies/`) | Already cleanly decoupled from LLM/Agent runtime. |
| `apps/backend/app/documents/` | Preserved in `app/documents/` | Existing PDF/OCR/XLSX pipeline remains intact. |
| `infrastructure/docker/` | Preserved in `infrastructure/docker/` | Referenced by `docs/architecture/tradeguard-core.md` and deployment docs. |
