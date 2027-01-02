# Changelog

Every change reached `main` through a pull request. This file maps each PR to its owner, module and content, so history can be traced without reading merge commits. Tags mark the milestones.

Owners: **Thành** (S3 agent runtime, `ryanqai`) · **An** (S1 data & evaluation, `PhamAn56`) · **Hiệp** (S2 harness, API, UI, `TolaHiep`) · **Hợp** (S4 engines & policy, `hop-vthi`).

To see the full diff of one PR: `git show <merge commit>` or `https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/<n>`.

## v2.1.0 — Live provider and cleanup (2027-01-01)

| PR | Date | Owner | Module | Change | Commit |
| --- | --- | --- | --- | --- | --- |
| [#30](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/30) | 2027-01-01 | Thành | S3 | Opt-in OpenAI-compatible live provider (Gemini preset) for Agent V2; off by default | `576a9ae` |
| [#29](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/29) | 2027-01-01 | Thành | repo | Remove redundant `.gitkeep` files and unused empty folders | `26d660c` |

## v2.0.0 — Competition release (2026-12-24 → 2026-12-29)

| PR | Date | Owner | Module | Change | Commit |
| --- | --- | --- | --- | --- | --- |
| [#28](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/28) | 2026-12-29 | Hiệp | S2 UI | Name payment checks that have not run instead of showing blank findings | `a683fec` |
| [#27](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/27) | 2026-12-28 | An | release | Final competition acceptance: model config (B01), pre-call budget (B02), decoupled Tier C metrics (D02), EN UI (E03), V2 CI gates (F03) | `9e996c5` |
| [#26](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/26) | 2026-12-24 | Hợp | S4 | INT-C07 default tests, refreshed dev acceptance evidence, safe Ruff fixes (REL-P6) | `0f005e2` |
| [#25](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/25) | 2026-12-24 | An | S1 | Integrate PR #24 onto main (S1-F01), harden eml / confirm-none (S1-F02/F03), eval output guard (REL-A6), Ruff and docs (REL-A4/A5) | `40bf990` |
| [#24](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/24) | 2026-12-24 | Hiệp | S2 | V2 flow runs end-to-end from the UI; approval blocked without the required role | `1b4f9cd` |
| [#23](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/23) | 2026-12-24 | Hiệp | S2 | Services coverage 97.7% and safe Ruff fixes (REL-H3, REL-H1 plan) | `81dc8bb` |
| [#22](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/22) | 2026-12-24 | Hiệp | S2 / memory | Reviewer feedback becomes a memory lesson; controller can revoke it (REL-H2) | `da2276f` |
| [#21](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/21) | 2026-12-24 | Hiệp | S2 UI | Badge distinguishes Live V2 from deterministic fallback (REL-H6) | `b25a3c6` |

## v1.5.0 — Cross-role integration (2026-12-20 → 2026-12-22)

| PR | Date | Owner | Module | Change | Commit |
| --- | --- | --- | --- | --- | --- |
| [#20](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/20) | 2026-12-22 | An | release | Product readiness, adaptive agent and memory A/B suites, competition submission package | `ef7ca9f` |
| [#19](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/19) | 2026-12-22 | An | integration | Final S1+S2+S3+S4 integration, canonical `rule_refs`, conflict resolution | `b0afcd9` |
| [#18](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/18) | 2026-12-22 | Thành | S3 | Accept S4 rule ids as evidence; fix V1.75 budget and mocked V2 NO_PROGRESS | `1883bb5` |
| [#17](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/17) | 2026-12-22 | An | S1 / eval | AN-02 10-scenario integrated acceptance, AN-06 Docker 3-pass, AN-07 final evaluation package | `8584bda` |
| [#16](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/16) | 2026-12-22 | An | S1 / eval | S1-A live runner hardening, S1-B dev dataset integrity, S1-C three-tier evaluation reports | `718337b` |
| [#15](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/15) | 2026-12-22 | Hiệp | S2 | Sync V2 safety UI selectors, ledger `confirmed_facts` / snapshot, post-PR #14 docs | `6e988bd` |
| [#14](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/14) | 2026-12-20 | An | S1 / eval | Human-confirmed fact registry, email evidence checks, PostgreSQL approval race tests, eval fixture fixes | `f9c7797` |
| [#13](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/13) | 2026-12-20 | Hiệp | S2 | Integrate V2 payment review, harness budgets and waiver controls | `addbf5c` |

## v1.0.0 — Agent V2 by role (2026-12-18 → 2026-12-19)

| PR | Date | Owner | Module | Change | Commit |
| --- | --- | --- | --- | --- | --- |
| [#12](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/12) | 2026-12-19 | Thành | S3 | Active-skill dispatch via S2 harness, verify-first V2 runs, experience memory L1/L2 | `3d43aed` |
| [#11](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/11) | 2026-12-19 | Hợp | S4 | Harness adapter, scoped waivers, unified readiness | `1dfa51f` |
| [#10](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/10) | 2026-12-19 | Hiệp | S2 | Harness and human control: READY-only approval, waiver API, audit P0 fixes | `d762fe9` |
| [#9](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/9) | 2026-12-19 | Hợp | S4 | Obligation Ledger, Policy Gate and OBL-AMT on the S1 payment contracts | `ae95296` |
| [#8](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/8) | 2026-12-19 | An | S1 | Finalize shared contracts, integration safety, evaluation readiness | `6ef1cec` |
| [#7](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/7) | 2026-12-18 | An | eval | Integration readiness and final acceptance reports | `3418f5c` |
| [#6](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/6) | 2026-12-18 | An | S1 / eval | PO reconstruction skill, hybrid extraction and grounding, document eval, ablation runner, holdout infrastructure, safety suite | `9959253` |
| [#5](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/5) | 2026-12-18 | An | S1 | Shared contracts (S1-01), trusted boundary (S1-02), Payment Request foundation (S1-03) | `658fa67` |
| [#4](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/4) | 2026-12-18 | Thành | docs | Agent V2 business document (workflow vs agent, skills, harness, novel cases) | `4e39324` |
| [#3](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/3) | 2026-12-18 | Thành | S3 | Agent V2 runtime | `2f3f4dc` |

## v0.1.0 — MVP and architecture (2026-12-08 → 2026-12-14)

| PR | Date | Owner | Module | Change | Commit |
| --- | --- | --- | --- | --- | --- |
| [#2](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/2) | 2026-12-14 | An | architecture | Scaffold Agent V2 module boundaries and skill layout | `121815c` |
| [#1](https://github.com/PhamAn56/Tradeguard-AI-Agent/pull/1) | 2026-12-14 | Thành | all | MVP end-to-end: core, documents, agent, UI, evaluation | `6ddf323` |
| — | 2026-12-08 | — | repo | Repository skeleton | `b23b040` |

## How to keep this history clean

- Merge every PR with **Squash and merge**: one PR becomes one commit on `main`, titled `type(scope): summary (#n)`.
- Title PRs as `feat|fix|docs|chore|test(s1|s2|s3|s4|eval): what changed`; never a bare branch name.
- Turn on **Settings → General → Automatically delete head branches**.
- Add a line to this file in the same PR, under the next version heading.
- Never force-push or rewrite `main` (see `AGENTS.md`).
