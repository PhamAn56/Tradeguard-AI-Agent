# TradeGuard AI — Performance, Reliability & Unit Economics Report (`REL-12`)

**Date:** 2026-12-22 · **Environment:** Linux Ubuntu 24.04, Python 3.12.16, Tesseract 5.3.4 (local) / 5.5.0 (Docker), PostgreSQL 16 Alpine  
**Strict Labeling:** Every number below is explicitly tagged as `Measured Deterministic`, `Scripted/Mocked`, or `Projected Assumption`. Live LLM API cost/latency is `BLOCKED_BY_CREDENTIALS`.

---

## 1. Measured Local Performance & Memory (`REL-12`)

| Benchmark / Workload | Sample Size | Median Latency | p95 Latency | Peak RSS | Error / Timeout | Evidence Type |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **V1 Dev Benchmark** (`python3 -m app benchmark --split dev`) | `N = 68` | `17.4 ms` | `20.8 ms` | — | `0%` | `Measured Deterministic` |
| **V2 Dev Ablation — V1** (`s4_ablation_runner`) | `N = 10` | `35.2 ms` | `60.8 ms` | `39.0 MB` (3-variant total `2.23 s`) | `0%` | `Measured Deterministic` |
| **V2 Dev Ablation — V1.75 Scheduler** (`62` tool calls) | `N = 10` (`8` non-READY) | `72.8 ms` | `92.0 ms` | `39.0 MB` | `0%` | `Measured Deterministic` |
| **V2 Dev Ablation — V2 Mocked** (`32` tool calls) | `N = 10` (`8` non-READY) | `55.3 ms` | `72.4 ms` | `39.0 MB` | `0%` | `Scripted/Mocked` |
| **Docker Clean E2E** (PG16 + OCR + API + UI, 4 cases × 3 runs) | `12` runs | `0.72–0.90 s` | `0.90 s` | — | `0%` (`3/3` clean) | `Measured Deterministic` |
| **Extraction Cache Hit Rate** (`s1_doc_eval.py`, warm pass) | `N = 15` docs | Cold vs Warm separated | — | — | `100%` warm hit | `Measured Deterministic` |

### Reliability & Fault-Tolerance Verified
- **Provider unavailable / timeout:** Fails safe to `SYSTEM_FAILURE` + deterministic fallback (`test_rel04_agent_hardening.py`), `0` unsafe `READY`.
- **Budget exhaustion & `NO_PROGRESS`:** Terminates cleanly at configured `Limits` (`test_rel04_agent_hardening.py`).
- **Concurrent approval & DB locking:** `11/11` PostgreSQL 16 concurrency & snapshot lifecycle tests PASS.

---

## 2. Unit Economics Model (Measured vs Projected)

Because TradeGuard AI is **deterministic-first**, clean `READY` transactions (`0` LLM investigation calls, `0` hybrid extraction calls on standard PDFs/Excel) incur **\$0.00 LLM API cost**. LLM tokens are consumed **only** on the exception / unseen-layout subset.

| Mode / Volume Scenario | LLM Invocation Rate (Assumption) | Est. API Cost / Tx | `100` tx/mo | `1,000` tx/mo | `10,000` tx/mo | Provenance |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **Deterministic Mode (V1 / V1.75 / Clean `READY`)** | `0%` | **\$0.00** | **\$0.00** | **\$0.00** | **\$0.00** | `Measured Deterministic` |
| **Hybrid + V2 Live (Low-exception mix)** | `20%` of tx invoke LLM *(~6K in / 1.5K out tok @ \$1/\$5 MTok)* | ~\$0.0027 blended | ~\$0.27 | ~\$2.70 | ~\$27.00 | `Projected Assumption` *(pending live metering)* |
| **Hybrid + V2 Live (High-exception mix)** | `50%` of tx invoke LLM *(~12K in / 3K out tok @ \$3/\$15 MTok)* | ~\$0.0405 blended | ~\$4.05 | ~\$40.50 | ~\$405.00 | `Projected Assumption` *(pending live metering)* |

> **Important Disclosure:** Projected API costs above are **commercial estimates** based on published Claude Haiku/Sonnet token-rate tiers and assumed exception rates. Actual metered token usage and cost per transaction will replace these projections once `ANTHROPIC_API_KEY` is provisioned (`BLOCKED_BY_CREDENTIALS`).
