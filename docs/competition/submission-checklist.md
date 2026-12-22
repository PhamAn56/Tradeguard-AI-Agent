# TradeGuard AI — Competition Submission Checklist (`FINAL-14`)

**Target Deadline:** 2027-01-02 · **Last Updated:** 2026-12-22

| # | Deliverable | Owner | Source / Artifact in Repo | Status | Notes / Action Needed |
| :-: | :--- | :---: | :--- | :---: | :--- |
| 1 | **Project Proposal PPT** | S5 (Trân) | Content ready in [`docs/competition/proposal-content.md`](proposal-content.md) + [`evaluation/reports/business_metrics_handoff.md`](../../evaluation/reports/business_metrics_handoff.md) | **READY_FOR_SLIDES** | Trân formats slides & completes commercial ROI model (keep measured vs assumed split) |
| 2 | **Demo Video (4 Cases)** | S2 + S5 | Script ready in [`docs/competition/demo-script.md`](demo-script.md); Docker 3/3 verified | **READY_TO_RECORD** | Record local Docker walkthrough; optionally re-record with live `ANTHROPIC_API_KEY` once provisioned |
| 3 | **Accessible Working Entry** | S2 (Hiệp) | [`infrastructure/docker/docker-compose.yml`](../../infrastructure/docker/docker-compose.yml) (`http://localhost:8000`) | **LOCAL_DOCKER_ONLY** | Not yet deployed to a public server (no paid hosting provisioned) |
| 4 | **Originality & Resource Disclosure** | All / S1 | [`docs/competition/originality-disclosure.md`](originality-disclosure.md) | **DONE** | Complete & verified |
| 5 | **Technical Architecture Report** | S1 + S2 + S3 + S4 | [`docs/architecture/final-system-architecture.md`](../architecture/final-system-architecture.md), [`shared-contracts.md`](../architecture/shared-contracts.md), [`module-ownership.md`](../architecture/module-ownership.md) | **DONE** | Reflects exact integrated codebase with Mermaid diagram |
| 6 | **GitHub Repository** | All | `https://github.com/PhamAn56/Tradeguard-AI-Agent` (`main` `b0afcd9`, CI PASS) | **DONE** | Merge final release-readiness PR after review |
| 7 | **Reproducible Evaluation Results** | S1 (An) | [`evaluation/reports/release_scorecard.md`](../../evaluation/reports/release_scorecard.md), [`final_agent_ablation_report.md`](../../evaluation/reports/final_agent_ablation_report.md), [`memory_ablation_report.md`](../../evaluation/reports/memory_ablation_report.md), [`final_document_intelligence_report.md`](../../evaluation/reports/final_document_intelligence_report.md), `evaluation/reports/raw/` | **PARTIAL** | Deterministic + scripted complete; Live LLM (`ANTHROPIC_API_KEY`) & Independent Holdout review still external blockers |
| 8 | **Past Project Experience** | Team | Team-provided bios / prior projects | **PENDING_TEAM_INPUT** | Not fabricated in repo; team to supply verified details directly |

> **Submission Rule:** Do NOT submit externally until Team NovaCore reviews the final PPT, Demo Video, and decides whether to run Live LLM evaluation before submission.
