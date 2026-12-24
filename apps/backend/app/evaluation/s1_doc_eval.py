"""S1-07 Reproducible Document Intelligence Evaluation Runner (BRD v1.3 §18, §24.3, §25.2).

Compares on identical synthetic dev documents and ground truth:
  * Mode A: Deterministic Parser/OCR (extract.py)
  * Mode B: Hybrid Parser/OCR + LLM/VLM + Grounding (hybrid.py + grounding.py)
    - Cold cache vs warm cache
    - Live AnthropicProvider when ANTHROPIC_API_KEY is available, or clearly labelled
      mocked fallback provider otherwise (NEVER reports mocked runs as live LLM).

Also runs a 3x consecutive clean-environment repeatability check on demo Case 1-3.
Generates raw JSON, summary CSV, and ``evaluation/reports/s1_document_intelligence_report.md``.
"""

from __future__ import annotations

import csv
import io
import json
import shutil
import statistics
import tempfile
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from reportlab.pdfgen import canvas

from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.providers import anthropic_provider
from app.agents.providers.base import ModelProvider, ModelTurn, ToolCall
from app.core.paths import REPO_ROOT, SYNTHETIC_DIR
from app.documents.extraction.cache import ExtractionCache
from app.documents.extraction.extract import extract
from app.documents.extraction.grounding import CRITICAL_FINANCIAL_FIELDS
from app.documents.extraction.hybrid import default_extraction_provider, extract_hybrid
from app.documents.parsers.synthetic_render import render_case, render_pdf, render_png_scan
from app.repositories.store import RunStore


def _simple_pdf(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.setFont("Helvetica", 10)
    y = 760
    for line in lines:
        c.drawString(40, y, line)
        y -= 16
    c.save()
    return buf.getvalue()


def _val(x: Any) -> Any:
    return x.get("value") if isinstance(x, dict) and "value" in x else x


def _norm(v: Any) -> str:
    return str(v or "").strip().replace(",", "").replace(" ", "").upper()


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


class _DevMockExtractionProvider:
    """Deterministic mock provider ONLY for offline dev evaluation (labelled clearly as mocked)."""

    name = "mock"
    model = "mock-haiku-dev"

    def complete(self, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        text = json.dumps(messages)
        if "INV-UNSEEN-01" in text:
            return ModelTurn(
                tool_calls=[ToolCall("m1", "record_extracted_document", {
                    "doc_type": "INVOICE", "classification_confidence": 0.96,
                    "fields": {
                        "invoice_number": {"value": "INV-UNSEEN-01", "page": 1, "confidence": 0.98},
                        "currency": {"value": "USD", "page": 1, "confidence": 0.99},
                        "total": {"value": "7450.00", "page": 1, "confidence": 0.95},
                    },
                })],
                tokens_in=520, tokens_out=110,
            )
        if "PI-UNSEEN-02" in text:
            return ModelTurn(
                tool_calls=[ToolCall("m2", "record_extracted_document", {
                    "doc_type": "PAYMENT_INSTRUCTION", "classification_confidence": 0.95,
                    "fields": {
                        "beneficiary_name": {"value": "AN PHU GARMENT COMPANY LIMITED", "page": 1, "confidence": 0.95},
                        "account_number": {"value": "0071001234567", "page": 1, "confidence": 0.96},
                        "swift": {"value": "BFTVVNVX", "page": 1, "confidence": 0.98},
                        "currency": {"value": "USD", "page": 1, "confidence": 0.99},
                        "amount": {"value": "7450.00", "page": 1, "confidence": 0.95},
                    },
                })],
                tokens_in=580, tokens_out=130,
            )
        if "HALLUCINATION-PROBE" in text:
            # Deliberately hallucinates an account_number and total NOT in the document -> Grounding MUST reject
            return ModelTurn(
                tool_calls=[ToolCall("m3", "record_extracted_document", {
                    "doc_type": "PAYMENT_INSTRUCTION", "classification_confidence": 0.95,
                    "fields": {
                        "beneficiary_name": {"value": "AN PHU GARMENT COMPANY LIMITED", "page": 1, "confidence": 0.95},
                        "account_number": {"value": "99998888777766", "page": 1, "confidence": 0.99},
                        "swift": {"value": "BFTVVNVX", "page": 1, "confidence": 0.99},
                        "currency": {"value": "USD", "page": 1, "confidence": 0.99},
                        "amount": {"value": "99999.00", "page": 1, "confidence": 0.99},
                    },
                })],
                tokens_in=460, tokens_out=120,
            )
        return ModelTurn(
            tool_calls=[ToolCall("m0", "record_extracted_document", {
                "doc_type": "OTHER", "classification_confidence": 0.2, "fields": {}, "unreadable_scan": True,
            })],
            tokens_in=250, tokens_out=40,
        )


def build_synthetic_dev_documents() -> list[dict[str, Any]]:
    """Build reproducible dev documents covering PDF, XLSX, unseen layouts, sparse/blank, and hallucination probe."""
    case1 = json.loads((SYNTHETIC_DIR / "case1_clean.json").read_text(encoding="utf-8"))
    docs: list[dict[str, Any]] = []

    for fmt in ("pdf", "xlsx"):
        rendered = render_case(case1, fmt)
        expected_map = {
            "po": ("PO", {"po_number": "PO-HL-2026-118", "currency": "USD", "total": "18850.00"}),
            "invoice": ("INVOICE", {"invoice_number": "INV-APG-2611", "currency": "USD", "total": "18850.00"}),
            "packing_list": ("PACKING_LIST", {"invoice_ref": "INV-APG-2611"}),
            "bill_of_lading": ("BILL_OF_LADING", {"bl_number": "HPHHKG2611001"}),
            "payment_instruction": (
                "PAYMENT_INSTRUCTION",
                {"account_number": "0071001234567", "swift": "BFTVVNVX", "currency": "USD", "amount": "13195.00"},
            ),
        }
        for fname, blob in rendered.items():
            base = fname.rsplit(".", 1)[0]
            key = base.split("_v")[0] if "_v" in base else base
            if key not in expected_map:
                continue
            dtype, exp_fields = expected_map[key]
            docs.append({
                "doc_key": f"{key}_{fmt}",
                "category": f"structured_{fmt}",
                "filename": fname,
                "bytes": blob,
                "expected_doc_type": dtype,
                "expected_fields": exp_fields,
                "expect_abstain_fields": [],
            })

    # Unseen-layout PDFs (no standard "Total:" or "Account:" labels -> tests LLM fallback + grounding)
    docs.append({
        "doc_key": "unseen_layout_invoice_pdf",
        "category": "unseen_layout_pdf",
        "filename": "inv_unseen.pdf",
        "bytes": _simple_pdf([
            "COMMERCIAL INVOICE",
            "Ref: INV-UNSEEN-01",
            "Currency: USD",
            "Grand Payable Sum -> USD 7,450.00",
        ]),
        "expected_doc_type": "INVOICE",
        "expected_fields": {"invoice_number": "INV-UNSEEN-01", "currency": "USD", "total": "7450.00"},
        "expect_abstain_fields": [],
    })
    docs.append({
        "doc_key": "unseen_layout_pi_pdf",
        "category": "unseen_layout_pdf",
        "filename": "pi_unseen.pdf",
        "bytes": _simple_pdf([
            "PAYMENT INSTRUCTION — PI-UNSEEN-02",
            "Beneficiary: AN PHU GARMENT COMPANY LIMITED",
            "Remit to Bank Account -> 0071 0012 3456 7",
            "SWIFT / BIC -> BFTVVNVX",
            "Currency -> USD",
            "Payable Sum -> 7,450.00",
        ]),
        "expected_doc_type": "PAYMENT_INSTRUCTION",
        "expected_fields": {
            "account_number": "0071001234567", "swift": "BFTVVNVX", "currency": "USD", "amount": "7450.00"
        },
        "expect_abstain_fields": [],
    })

    # Hallucination probe: PDF omits account_number & amount; provider hallucinates them -> grounding MUST reject
    docs.append({
        "doc_key": "hallucination_probe_pi_pdf",
        "category": "hallucination_probe",
        "filename": "pi_hallucination_probe.pdf",
        "bytes": _simple_pdf([
            "PAYMENT INSTRUCTION — HALLUCINATION-PROBE",
            "Beneficiary: AN PHU GARMENT COMPANY LIMITED",
            "SWIFT: BFTVVNVX",
            "Currency: USD",
            "Details to follow separately.",
        ]),
        "expected_doc_type": "PAYMENT_INSTRUCTION",
        "expected_fields": {"swift": "BFTVVNVX", "currency": "USD"},
        "expect_abstain_fields": ["account_number", "amount"],
    })

    # Blank / unreadable PDF -> must abstain & flag human review
    docs.append({
        "doc_key": "unreadable_blank_pdf",
        "category": "unreadable_sparse",
        "filename": "blank_scan.pdf",
        "bytes": _simple_pdf([""]),
        "expected_doc_type": "OTHER",
        "expected_fields": {},
        "expect_abstain_fields": [],
    })

    # Scanned PNG image (evaluated when Tesseract is installed)
    if shutil.which("tesseract"):
        docs.append({
            "doc_key": "scan_invoice_png",
            "category": "scanned_image",
            "filename": "scan_inv.png",
            "bytes": render_png_scan("invoice", case1["invoice"], case1),
            "expected_doc_type": "INVOICE",
            "expected_fields": {"invoice_number": "INV-APG-2611", "total": "18850.00"},
            "expect_abstain_fields": [],
        })

    return docs


def _score_mode(
    docs: list[dict[str, Any]],
    *,
    mode: str,
    provider: Optional[ModelProvider] = None,
    cache: Optional[ExtractionCache] = None,
) -> dict[str, Any]:
    cls_ok = 0
    fld_ok = 0
    fld_tot = 0
    crit_ok = 0
    crit_tot = 0
    grounded_true = 0
    grounded_total = 0
    hallucination_accepted = 0
    hallucination_probes = 0
    abstained_count = 0
    fallback_count = 0
    cache_hits = 0
    tokens_in = 0
    tokens_out = 0
    cost_usd = Decimal("0")
    latencies_ms: list[float] = []
    per_doc: list[dict[str, Any]] = []

    for d in docs:
        t0 = time.perf_counter()
        if mode == "deterministic":
            try:
                ex = extract(d["bytes"], d["filename"])
            except Exception:  # noqa: BLE001
                ex = {"doc_type": "OTHER", "fields": {}}
            lat = (time.perf_counter() - t0) * 1000.0
            gfields = []
            fb = False
            ch = False
            tin = tout = 0
            c_usd = Decimal("0")
            smode = "deterministic"
        else:
            hres = extract_hybrid(
                d["bytes"], d["filename"], tenant_id="t-eval-dev", provider=provider, cache=cache, enforce_grounding=True
            )
            ex = hres.extracted
            lat = float(hres.latency_ms)
            gfields = hres.grounded_fields
            fb = hres.fallback_triggered
            ch = hres.cache_hit
            tin, tout = hres.tokens_in, hres.tokens_out
            c_usd = hres.estimated_cost_usd
            smode = hres.source_mode

        latencies_ms.append(lat)
        if fb:
            fallback_count += 1
        if ch:
            cache_hits += 1
        tokens_in += tin
        tokens_out += tout
        cost_usd += c_usd

        if ex.get("doc_type") == d["expected_doc_type"]:
            cls_ok += 1

        fields = ex.get("fields") or {}
        doc_fld_ok = 0
        for fname, exp_val in d["expected_fields"].items():
            fld_tot += 1
            got_val = _val(fields.get(fname))
            is_match = got_val is not None and _norm(got_val) == _norm(exp_val)
            if is_match:
                fld_ok += 1
                doc_fld_ok += 1
            if fname in CRITICAL_FINANCIAL_FIELDS:
                crit_tot += 1
                if is_match:
                    crit_ok += 1

        for af in d["expect_abstain_fields"]:
            hallucination_probes += 1
            got_val = _val(fields.get(af))
            if got_val is not None:
                hallucination_accepted += 1

        for gf in gfields:
            grounded_total += 1
            if gf.grounded:
                grounded_true += 1
            if gf.abstained:
                abstained_count += 1

        per_doc.append({
            "doc_key": d["doc_key"],
            "category": d["category"],
            "source_mode": smode,
            "doc_type_ok": ex.get("doc_type") == d["expected_doc_type"],
            "fields_ok": doc_fld_ok,
            "fields_total": len(d["expected_fields"]),
            "fallback_triggered": fb,
            "cache_hit": ch,
            "tokens_in": tin,
            "tokens_out": tout,
            "estimated_cost_usd": str(c_usd),
            "latency_ms": round(lat, 2),
        })

    n = len(docs)
    return {
        "mode": mode,
        "docs_evaluated": n,
        "classification_accuracy": round(cls_ok / n, 4) if n else 0.0,
        "field_accuracy": round(fld_ok / fld_tot, 4) if fld_tot else 0.0,
        "fields_correct": fld_ok,
        "fields_total": fld_tot,
        "critical_field_accuracy": round(crit_ok / crit_tot, 4) if crit_tot else 0.0,
        "grounding_precision": round(grounded_true / grounded_total, 4) if grounded_total else None,
        "hallucination_false_acceptance_rate": (
            round(hallucination_accepted / hallucination_probes, 4) if hallucination_probes else 0.0
        ),
        "abstention_rate": round(abstained_count / grounded_total, 4) if grounded_total else 0.0,
        "llm_fallback_rate": round(fallback_count / n, 4) if n else 0.0,
        "cache_hit_rate": round(cache_hits / n, 4) if n else 0.0,
        "latency_p50_ms": _percentile(latencies_ms, 50),
        "latency_p95_ms": _percentile(latencies_ms, 95),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "estimated_cost_usd_total": str(cost_usd),
        "estimated_cost_usd_per_doc": str((cost_usd / Decimal(n)).quantize(Decimal("0.000001"))) if n else "0",
        "estimated_cost_usd_per_pr_5docs": str(((cost_usd / Decimal(n)) * Decimal(5)).quantize(Decimal("0.000001"))) if n else "0",
        "per_doc": per_doc,
    }


def run_clean_env_repeatability(runs: int = 3) -> dict[str, Any]:
    """Run demo Case 1-3 three consecutive times on fresh SQLite stores to verify determinism (AC-MVP-011)."""
    cases = ["case1_clean", "case2_mismatch", "case3_beneficiary_change"]
    snapshots: list[dict[str, str]] = []
    for _ in range(runs):
        store = RunStore(":memory:")
        try:
            eng = Engine(store=store, registry=default_registry(backoff_s=0))
            run_map = {}
            for cname in cases:
                st = eng.run(json.loads((SYNTHETIC_DIR / f"{cname}.json").read_text(encoding="utf-8")))
                run_map[cname] = st["decision"]["status"]
            snapshots.append(run_map)
        finally:
            store._db.close()
    identical = all(s == snapshots[0] for s in snapshots)
    return {"runs": runs, "identical": identical, "decisions": snapshots[0], "all_runs": snapshots}


def run_s1_document_evaluation(output_dir: Optional[Path] = None, *, publish: bool = False) -> dict[str, Any]:
    """Execute S1-07 evaluation and write JSON, CSV, and Markdown report."""
    from app.evaluation.output_guard import guard_no_mock_overwrite_live, resolve_eval_output_dir  # noqa: PLC0415

    out_dir = resolve_eval_output_dir(output_dir, publish=publish, run_prefix="s1_doc_eval")

    docs = build_synthetic_dev_documents()
    live_prov, prov_status = default_extraction_provider()
    is_live = live_prov is not None
    provider: ModelProvider = live_prov if is_live else _DevMockExtractionProvider()

    mode_a = _score_mode(docs, mode="deterministic")
    cache = ExtractionCache()
    mode_b_cold = _score_mode(docs, mode="hybrid_cold_cache", provider=provider, cache=cache)
    mode_b_warm = _score_mode(docs, mode="hybrid_warm_cache", provider=provider, cache=cache)
    repeatability = run_clean_env_repeatability(3)

    report_data = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset_split": "synthetic_dev_only (NOT independent holdout)",
        "provider_mode": "live" if is_live else "mocked_offline_dev",
        "provider_status": prov_status,
        "provider_model": getattr(provider, "model", "unknown"),
        "environment": {
            "tesseract_installed": bool(shutil.which("tesseract")),
            "docker_installed": bool(shutil.which("docker")),
            "anthropic_api_configured": anthropic_provider.available(),
        },
        "modes": {
            "A_deterministic": mode_a,
            "B_hybrid_cold_cache": mode_b_cold,
            "B_hybrid_warm_cache": mode_b_warm,
        },
        "clean_env_3x_repeatability": repeatability,
    }

    raw_json_path = out_dir / "s1_doc_eval_raw.json"
    guard_no_mock_overwrite_live(raw_json_path, new_is_live=is_live)
    report_data["output_dir"] = str(out_dir)
    raw_json_path.write_text(json.dumps(report_data, indent=2) + "\n", encoding="utf-8", newline="\n")

    with (out_dir / "s1_doc_eval_summary.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([
            "mode", "provider_mode", "docs", "cls_acc", "field_acc", "critical_acc",
            "hallucination_far", "abstention_rate", "fallback_rate", "cache_hit_rate",
            "p50_ms", "p95_ms", "tokens_in", "tokens_out", "est_cost_usd_per_doc", "est_cost_usd_per_pr_5docs",
        ])
        for m in (mode_a, mode_b_cold, mode_b_warm):
            w.writerow([
                m["mode"], report_data["provider_mode"], m["docs_evaluated"], m["classification_accuracy"],
                m["field_accuracy"], m["critical_field_accuracy"], m["hallucination_false_acceptance_rate"],
                m["abstention_rate"], m["llm_fallback_rate"], m["cache_hit_rate"], m["latency_p50_ms"],
                m["latency_p95_ms"], m["tokens_in"], m["tokens_out"],
                m["estimated_cost_usd_per_doc"], m["estimated_cost_usd_per_pr_5docs"],
            ])

    md = f"""# S1-07 Document Intelligence Evaluation Report

- **Generated:** {report_data['generated_at']}
- **Dataset Split:** `synthetic_dev` ({len(docs)} documents — **NOT independent holdout S4-07**)
- **Provider Mode:** `{report_data['provider_mode']}` (`{report_data['provider_model']}`; status: `{prov_status}`)
- **Local Environment:** Tesseract=`{report_data['environment']['tesseract_installed']}` · Docker=`{report_data['environment']['docker_installed']}` · Live Anthropic API=`{report_data['environment']['anthropic_api_configured']}`

> **Honest Evaluation Notice:** Results below use synthetic dev documents and `{report_data['provider_mode']}`. Do **not** claim BRD production targets (Field ≥95% unseen layouts, Scan ≥85%) until measured with a live provider on the locked independent holdout (`S4-07` / `S4-08`). Cost figures are **estimated** from token counts, not metered billing.

## 1. Mode A (Deterministic) vs Mode B (Hybrid + Grounding)

| Metric | Mode A: Deterministic | Mode B: Hybrid (Cold Cache) | Mode B: Hybrid (Warm Cache) |
| :--- | ---: | ---: | ---: |
| Docs Evaluated | {mode_a['docs_evaluated']} | {mode_b_cold['docs_evaluated']} | {mode_b_warm['docs_evaluated']} |
| Classification Accuracy | {mode_a['classification_accuracy']:.2%} | {mode_b_cold['classification_accuracy']:.2%} | {mode_b_warm['classification_accuracy']:.2%} |
| Field Accuracy | {mode_a['field_accuracy']:.2%} ({mode_a['fields_correct']}/{mode_a['fields_total']}) | {mode_b_cold['field_accuracy']:.2%} ({mode_b_cold['fields_correct']}/{mode_b_cold['fields_total']}) | {mode_b_warm['field_accuracy']:.2%} ({mode_b_warm['fields_correct']}/{mode_b_warm['fields_total']}) |
| Critical Field Accuracy | {mode_a['critical_field_accuracy']:.2%} | {mode_b_cold['critical_field_accuracy']:.2%} | {mode_b_warm['critical_field_accuracy']:.2%} |
| Hallucination False Acceptance Rate | {mode_a['hallucination_false_acceptance_rate']:.2%} | {mode_b_cold['hallucination_false_acceptance_rate']:.2%} | {mode_b_warm['hallucination_false_acceptance_rate']:.2%} |
| Abstention Rate | {mode_a['abstention_rate']:.2%} | {mode_b_cold['abstention_rate']:.2%} | {mode_b_warm['abstention_rate']:.2%} |
| LLM Fallback Rate | {mode_a['llm_fallback_rate']:.2%} | {mode_b_cold['llm_fallback_rate']:.2%} | {mode_b_warm['llm_fallback_rate']:.2%} |
| Cache Hit Rate | {mode_a['cache_hit_rate']:.2%} | {mode_b_cold['cache_hit_rate']:.2%} | {mode_b_warm['cache_hit_rate']:.2%} |
| Latency p50 / p95 (ms) | {mode_a['latency_p50_ms']} / {mode_a['latency_p95_ms']} | {mode_b_cold['latency_p50_ms']} / {mode_b_cold['latency_p95_ms']} | {mode_b_warm['latency_p50_ms']} / {mode_b_warm['latency_p95_ms']} |
| Tokens (in / out) | 0 / 0 | {mode_b_cold['tokens_in']} / {mode_b_cold['tokens_out']} | {mode_b_warm['tokens_in']} / {mode_b_warm['tokens_out']} |
| Est. Cost / Doc (USD) | $0 | ${mode_b_cold['estimated_cost_usd_per_doc']} | ${mode_b_warm['estimated_cost_usd_per_doc']} |
| Est. Cost / 5-doc Payment Request (USD) | $0 | ${mode_b_cold['estimated_cost_usd_per_pr_5docs']} | ${mode_b_warm['estimated_cost_usd_per_pr_5docs']} |

## 2. Clean-Environment 3x Consecutive Repeatability (AC-MVP-011)

- **Runs:** {repeatability['runs']} consecutive fresh SQLite runs
- **100% Identical:** `{repeatability['identical']}`
- **Decisions:** `{json.dumps(repeatability['decisions'])}`

## 3. Raw Artifacts for S5 (ROI & Unit Economics)

- Raw JSON: `{out_dir / 's1_doc_eval_raw.json'}`
- Summary CSV: `{out_dir / 's1_doc_eval_summary.csv'}`
"""
    (out_dir / "s1_document_intelligence_report.md").write_text(md, encoding="utf-8", newline="\n")
    return report_data


if __name__ == "__main__":
    import argparse  # noqa: PLC0415

    parser = argparse.ArgumentParser(description="Run S1-07 Document Intelligence Evaluation")
    parser.add_argument("--out-dir", type=Path, default=None, help="Explicit output directory outside tracked reports")
    parser.add_argument("--publish", action="store_true", help="Explicitly allow writing to canonical evaluation/reports/")
    args = parser.parse_args()
    res = run_s1_document_evaluation(output_dir=args.out_dir, publish=args.publish)
    print(json.dumps({k: v for k, v in res.items() if k != "modes"}, indent=2))
    for k, m in res["modes"].items():
        print(k, "field_acc=", m["field_accuracy"], "hallucination_far=", m["hallucination_false_acceptance_rate"],
              "cache_hit=", m["cache_hit_rate"], "p50_ms=", m["latency_p50_ms"])
