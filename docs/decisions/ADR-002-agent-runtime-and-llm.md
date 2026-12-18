# ADR-002: Agent V2 runtime, LLM provider and cost cap (S3-01)

- **Status**: Accepted (S3, Thành) — 2026-12-17
- **Scope**: S3-01, S3-02, S3-03; reviewers S2 (harness), S4 (gate)

Tài liệu nghiệp vụ đi kèm: [agent-v2-tai-lieu-nghiep-vu.md](../architecture/agent-v2-tai-lieu-nghiep-vu.md).

## Decision

1. **Loop**: a plain tool-use loop, `app/agents/runtime/agent_loop.py` (< 150 lines, enforced by a test): call model → parse tool calls → dispatch through the harness → append results → repeat or stop. No LangGraph, no multi-agent framework.
2. **Separation**: the loop does not contain the tool registry (`app/tools/registry/`), skills (`app/skills/registry/`), budget/no-progress/trace (`app/harness/`) or the gate (`app/agents/runtime/gate_bridge.py` → to be replaced by S4 `app/policies/`).
3. **When the agent runs**: only when the deterministic gate is not `READY`. The gate after the run is the gate before it; nothing the agent records can produce `READY` (asserted in code and tests).
4. **LLM**: Claude via the Anthropic Messages API. Agent: `claude-sonnet-5-5` (env `TG_AGENT_MODEL`). Extraction (S1): `claude-haiku-5-5` if it meets AC-MVP-007, otherwise Sonnet. `temperature=0`. Optional dependency: `pip install -e ".[agent]"` + `ANTHROPIC_API_KEY`.
5. **No LLM configured** → the V1.75 rule scheduler runs on the same tools and the result says `fallback to V1.75`. Mandatory checks never depend on the LLM.
6. **Cost cap per run** (harness defaults, masterplan S2-03): 15 model steps, 150k input tokens, 90 s, 3 steps without progress, 3 refused calls, 1 retry for read-only tools.
7. **Stop reasons (7)**: `COMPLETED`, `WAITING_HUMAN`, `WAITING_EXTERNAL`, `BUDGET_EXHAUSTED`, `NO_PROGRESS`, `POLICY_DENIED`, `SYSTEM_FAILURE`. The last four are abnormal: V1 template tasks are attached as fallback and the gate is unchanged.

## Skill = instructions + allowlist

`app/skills/<name>/SKILL.md` front matter declares `id`, `status`, `mode`, `activates_on` (obligations) and `tools` (allowlist). The runtime loads every `implemented` skill whose obligations are open, puts their instructions in the system prompt and shows the model only the union of their tools. Scaffolded skills (`SKILL-001`, `SKILL-003`, owned by S1) are never offered.

## Tools (V2 Tool Registry)

| Kind | Tools |
| --- | --- |
| Read | `read_ledger`, `read_doc_page`, `read_master`, `compare_beneficiary`, `read_history`, `search_emails`, `compare_po_revisions` |
| Control (records only) | `propose_fact` (pending human confirmation; bank fields refused), `create_task` (callback phone must equal the master number), `draft_request` (never sent; phones, links, emails from documents removed), `finish` |

Tools that would pay, send, approve, waive or edit master data/rules cannot be registered (`FORBIDDEN_TOOL_NAMES`).

## Interim parts owned by other scopes

- `app/harness/{budget,trace,stop_reasons}.py` — interim implementation so the loop has real limits; **S2 (Hiệp) owns and may replace** (S2-02/03/06).
- `app/agents/runtime/gate_bridge.py` — obligation/gate view derived from the V1 decision; **replace with S4's ledger and gate** (S4-02/03) when they land.
- `datasets/synthetic/emails/` and `callback_contact` in the master file — synthetic demo data; **S1 (Hợp) to review**.

## Not verified yet

- No run against the real Claude API has been made in CI (no key in CI). Tests use deterministic test doubles. Token cost and latency per case must be measured with a key (S2-06, S4-08).
- The ≥20-case independent holdout (S4-07) does not exist yet, so V2 vs V1.75 (AC-MVP-005) is not measured.
