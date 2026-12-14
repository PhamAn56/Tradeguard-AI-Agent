/* TradeGuard AI — G01 dashboard / evidence viewer + G02 review. No build step. */
(() => {
  "use strict";

  const TENANT = "t-harbourline";
  const DEMO_REVISIONS = { "TX-2026-0002": "case2_mismatch_revised.json" };
  const DEMO_PDF_REVISIONS = { "TX-INV-APG-2612": "datasets/synthetic/pdf/case2_revision" };
  const $app = document.getElementById("app");
  const $toast = document.getElementById("toast");
  const $pick = document.getElementById("filepick");
  const $reviewer = document.getElementById("reviewer");

  // ---------------------------------------------------------------- utils
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* storage unavailable */ } },
  };

  let toastTimer;
  function toast(msg, bad = false) {
    $toast.textContent = msg;
    $toast.className = bad ? "bad" : "";
    $toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => ($toast.hidden = true), bad ? 6000 : 3000);
  }

  async function api(path, opts = {}) {
    const headers = { "X-Tenant-Id": TENANT, ...(opts.headers || {}) };
    if (opts.json !== undefined) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.json);
    }
    const res = await fetch(path, { ...opts, headers });
    let data = null;
    try { data = await res.json(); } catch { /* non-JSON */ }
    if (!res.ok) {
      const d = data && data.detail;
      const msg = typeof d === "string" ? d : d && d.message
        ? `${d.message}: ${(d.errors || []).map((e) => e.error.split("\n")[0]).join("; ")}`
        : `Request failed (${res.status})`;
      const err = new Error(msg); err.status = res.status; err.data = data; throw err;
    }
    return data;
  }

  const fmtTime = (iso) => {
    if (!iso) return "";
    const d = new Date(iso);
    return d.toLocaleString(window.TG_LOCALE || "en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
  };
  const fmtMoney = (v, cur) => {
    if (v === null || v === undefined || v === "") return "—";
    const n = Number(v);
    if (Number.isNaN(n)) return esc(v);
    return `${cur ? esc(cur) + " " : ""}${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  };
  const fmtVal = (v) => {
    if (v === null || v === undefined || v === "") return '<span class="muted">—</span>';
    if (typeof v === "boolean") return v ? "Yes" : "No";
    if (typeof v === "string" && /^-?\d+\.\d+$/.test(v)) {
      return Number(v).toLocaleString("en-US", { minimumFractionDigits: v.split(".")[1].length > 2 ? 2 : 2, maximumFractionDigits: 4 });
    }
    return esc(v);
  };
  const pretty = (k) => k.replace(/_kg$/, " (kg)").replace(/_/g, " ").replace(/\bpo\b/i, "PO").replace(/^\w/, (c) => c.toUpperCase());

  const DECISION = {
    ready_for_approval: ["Ready for approval", "ok"],
    needs_review: ["Needs review", "warn"],
    blocked: ["Blocked", "bad"],
  };
  const RUN = {
    awaiting_review: ["Awaiting review", "neutral"],
    approved: ["Approved", "ok"],
    rejected: ["Rejected", "bad"],
    fix_requested: ["Fix requested", "warn"],
    superseded: ["Superseded", "neutral"],
    failed: ["Failed", "bad"],
  };
  const badge = (map, key) => {
    const [label, cls] = map[key] || [key || "—", "neutral"];
    return `<span class="badge ${cls}">${esc(label)}</span>`;
  };

  const ICON = {
    upload: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 16V4M7 9l5-5 5 5M4 20h16"/></svg>',
    file: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M9 14h6M9 18h4"/></svg>',
    lock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>',
    ok: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/></svg>',
    warn: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l10 18H2z"/><path d="M12 10v4M12 18h.01"/></svg>',
    bad: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/></svg>',
    report: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 2h9l5 5v15H6z"/><path d="M14 2v6h6M9 13h8M9 17h8"/></svg>',
  };

  // reviewer identity (top bar)
  $reviewer.value = store.get("tg.reviewer") || "";
  $reviewer.addEventListener("input", () => store.set("tg.reviewer", $reviewer.value.trim()));
  const reviewer = () => $reviewer.value.trim();

  // ---------------------------------------------------------------- upload
  let pendingRevision = null;
  function pickFile(revisionOf = null) {
    pendingRevision = revisionOf;
    $pick.value = "";
    $pick.click();
  }
  $pick.addEventListener("change", () => { if ($pick.files.length) uploadFiles([...$pick.files], pendingRevision); });

  const READER = { pdf_text: "PDF text", pdf_ocr: "scanned PDF (OCR)", image_ocr: "image (OCR)", xlsx: "Excel" };

  async function uploadFiles(files, revisionOf) {
    if (files.length === 1 && /\.json$/i.test(files[0].name)) {
      const fd = new FormData();
      fd.append("file", files[0]);
      const q = revisionOf ? `?revision_of=${encodeURIComponent(revisionOf)}` : "";
      toast(`Checking ${files[0].name}…`);
      try {
        const r = await api(`/api/runs${q}`, { method: "POST", body: fd });
        toast(r.deduplicated ? "Same documents as an earlier check — showing that result." : "Check complete.");
        location.hash = `#/run/${r.run_id}`;
      } catch (e) { toast(e.message, true); }
      return;
    }
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    if (revisionOf) fd.append("revision_of", revisionOf);
    toast(`Reading ${files.length} document${files.length === 1 ? "" : "s"}…`);
    try {
      const job = await api("/api/batches", { method: "POST", body: fd });
      const used = job.files.filter((f) => f.status === "used");
      const skipped = job.files.filter((f) => f.status !== "used");
      toast(`${used.length} document${used.length === 1 ? "" : "s"} read` +
        (skipped.length ? ` · ${skipped.length} not used: ${skipped.map((f) => f.filename).join(", ")}` : "") +
        (job.deduplicated ? " · same files as before" : ""), skipped.length > 0);
      location.hash = `#/run/${job.run_id}`;
    } catch (e) {
      const files = e.data && e.data.job && e.data.job.files;
      toast(e.message + (files && files.length ? ` (${files.map((f) => `${f.filename}: ${f.message || f.status}`).join("; ")})` : ""), true);
    }
  }

  // ---------------------------------------------------------------- list (G01)
  async function viewList() {
    $app.innerHTML = '<div class="loading"><span class="spin"></span>Loading transactions…</div>';
    let txs;
    try { txs = await api("/api/transactions"); } catch (e) { return fail(e); }

    const n = (s) => txs.filter((t) => t.decision === s).length;
    const rows = txs.map((t) => `
      <tr data-run="${esc(t.run_id)}">
        <td><span class="tx-id">${esc(t.transaction_id)}</span><div class="muted small">${esc(t.po_number || "")}</div></td>
        <td>${esc(t.supplier_id || "—")}</td>
        <td>${esc(t.invoice_number || "—")}</td>
        <td class="num">${fmtMoney(t.amount, t.currency)}</td>
        <td>${badge(DECISION, t.decision)}</td>
        <td class="num">${t.open_findings || '<span class="muted">0</span>'}</td>
        <td>${badge(RUN, t.status)}</td>
        <td class="num">${t.runs > 1 ? `v${t.runs}` : "v1"}</td>
        <td class="muted small">${fmtTime(t.created_at)}</td>
      </tr>`).join("");

    $app.innerHTML = `
      <div class="page-head">
        <div>
          <h1>Transactions</h1>
          <p>Each T/T payment is checked against the approved PO, the shipping documents and the verified beneficiary before anyone approves it.</p>
        </div>
        <div class="row">
          <button class="btn ghost" id="seed">Load demo cases</button>
          <button class="btn primary" id="up">${ICON.upload} Upload transaction</button>
        </div>
      </div>

      <div class="stats">
        <div class="card stat"><div class="k">Transactions</div><div class="v">${txs.length}</div></div>
        <div class="card stat ok"><div class="k">Ready for approval</div><div class="v">${n("ready_for_approval")}</div></div>
        <div class="card stat warn"><div class="k">Needs review</div><div class="v">${n("needs_review")}</div></div>
        <div class="card stat bad"><div class="k">Blocked</div><div class="v">${n("blocked")}</div></div>
      </div>

      <div class="drop" id="drop">
        <div class="ico">${ICON.file}</div>
        <div class="txt"><b>Drop a transaction's documents here</b>
          <span class="muted small">PO, invoice, packing list, B/L and payment instruction as PDF, scan (PNG/JPG) or Excel, all at once. A prepared transaction JSON also works.</span></div>
        <button class="btn" id="up2">Choose file</button>
      </div>

      <div class="card">
        ${txs.length ? `
        <table class="tx">
          <thead><tr>
            <th>Transaction</th><th>Supplier</th><th>Invoice</th><th class="num">Amount</th>
            <th>Readiness</th><th class="num">Open findings</th><th>Review</th><th class="num">Version</th><th>Checked</th>
          </tr></thead>
          <tbody>${rows}</tbody>
        </table>` : `
        <div class="empty">
          <h2>No transactions yet</h2>
          <p>Upload a transaction file, or load the three demo cases: a clean shipment, a document mismatch and a changed bank account.</p>
          <button class="btn primary" id="seed2">Load demo cases</button>
        </div>`}
      </div>`;

    const seed = async () => {
      try { await api("/api/demo/seed", { method: "POST" }); toast("Demo cases loaded."); viewList(); }
      catch (e) { toast(e.message, true); }
    };
    document.getElementById("seed").onclick = seed;
    const s2 = document.getElementById("seed2"); if (s2) s2.onclick = seed;
    document.getElementById("up").onclick = () => pickFile();
    document.getElementById("up2").onclick = () => pickFile();
    $app.querySelectorAll("tr[data-run]").forEach((tr) => (tr.onclick = () => (location.hash = `#/run/${tr.dataset.run}`)));

    const drop = document.getElementById("drop");
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (e) => {
      e.preventDefault(); drop.classList.remove("over");
      if (e.dataTransfer.files.length) uploadFiles([...e.dataTransfer.files], null);
    });
  }

  // ---------------------------------------------------------------- detail (G01 + G02)
  const ui = { showAll: false, selected: null, doc: null, acked: new Set(), runId: null };

  async function viewRun(runId) {
    if (ui.runId !== runId) Object.assign(ui, { showAll: false, selected: null, doc: null, acked: new Set(), runId });
    $app.innerHTML = '<div class="loading"><span class="spin"></span>Loading check…</div>';
    let d;
    try { d = await api(`/api/runs/${encodeURIComponent(runId)}`); } catch (e) { return fail(e); }
    renderRun(d);
  }

  function renderRun(d) {
    const dec = d.decision || {};
    const findings = dec.findings || [];
    const open = findings.filter((f) => f.outcome !== "pass" && f.severity !== "info");
    const visible = ui.showAll ? findings : open;
    const crit = open.filter((f) => f.severity === "critical").length;
    const appr = d.approval;
    const key = (f) => `${f.rule_id}|${f.subject || ""}`;
    const showAck = appr.can_approve && appr.requires_ack.length > 0;

    if (!ui.doc && d.docs.length) {
      const first = open.find((f) => f.evidence.length);
      ui.doc = first ? first.evidence[0].doc_id : d.docs[0].doc_id;
      if (first && !ui.selected) ui.selected = key(first);
    }

    // banner
    let banner;
    const last = appr.last;
    if (d.status === "superseded") {
      const latest = d.history.find((h) => h.status !== "superseded");
      banner = `<div class="banner neutral">${ICON.warn}<div><b>This version was replaced by a newer upload.</b>
        ${latest ? `Review the <a href="#/run/${esc(latest.run_id)}">latest version</a>. Approvals on this version no longer apply.` : ""}</div></div>`;
    } else if (d.status === "approved") {
      banner = `<div class="banner ok">${ICON.ok}<div><b>Approved by ${esc(last.reviewer)} · ${fmtTime(last.at)}</b>
        Valid for this exact set of document versions. Payment itself is executed outside TradeGuard.</div></div>`;
    } else if (d.status === "rejected") {
      banner = `<div class="banner bad">${ICON.bad}<div><b>Rejected by ${esc(last.reviewer)}</b>${esc(last.note || "")}</div></div>`;
    } else if (dec.status === "blocked") {
      banner = `<div class="banner bad">${ICON.bad}<div><b>Payment blocked — ${crit} critical issue${crit === 1 ? "" : "s"}.</b>
        Approval is disabled. Resolve the issues, then upload the corrected documents as a revision.</div></div>`;
    } else if (dec.status === "needs_review") {
      banner = `<div class="banner warn">${ICON.warn}<div><b>${open.length} finding${open.length === 1 ? "" : "s"} need a reviewer's decision.</b>
        Acknowledge each one with a reason before approving, or request a fix.</div></div>`;
    } else {
      banner = `<div class="banner ok">${ICON.ok}<div><b>All ${dec.counts?.pass || 0} checks passed.</b>
        Ready for human approval.</div></div>`;
    }
    if (d.status === "fix_requested") {
      banner += `<div class="banner warn">${ICON.warn}<div><b>Fix requested by ${esc(last.reviewer)}</b>${esc(last.note || "")}</div></div>`;
    }
    if (d.changed_docs.length && d.status !== "superseded") {
      banner += `<div class="banner neutral">${ICON.file}<div><b>Re-checked after a revision.</b>
        Changed documents: ${d.changed_docs.map(esc).join(", ")}. All rules were run again on the new versions.</div></div>`;
    }

    const docWithIssue = new Set(open.flatMap((f) => f.evidence.map((e) => e.doc_id)));
    const findingHtml = visible.map((f) => {
      const k = key(f);
      const srcs = [...new Map(f.evidence.map((e) => [`${e.doc_id}|${e.doc_version}|${e.page}`, e])).values()];
      const isOpen = f.outcome !== "pass" && f.severity !== "info";
      return `
      <div class="finding ${ui.selected === k ? "sel" : ""}" data-key="${esc(k)}" data-doc="${esc(srcs[0]?.doc_id || "")}">
        <span class="sev ${esc(f.severity)}" title="${esc(f.severity)}"></span>
        <div>
          <div class="f-top">
            <span class="rule">${esc(f.rule_id)}</span>
            <span class="badge plain ${f.outcome === "fail" ? "bad" : f.outcome === "abstain" ? "warn" : "ok"}">${esc(f.outcome === "abstain" ? "needs review" : f.outcome)}</span>
            <span class="muted small">${esc(f.severity)}</span>
            ${f.subject ? `<span class="f-subj">· ${esc(f.subject)}</span>` : ""}
          </div>
          <div class="f-msg">${esc(f.message)}</div>
          ${f.expected || f.actual ? `<div class="diff">
            ${f.expected ? `<span class="muted">expected</span><span class="exp">${esc(f.expected)}</span>` : ""}
            ${f.actual ? `<span class="muted">found</span><span class="act">${esc(f.actual)}</span>` : ""}
          </div>` : ""}
          ${srcs.length ? `<div class="srcs">${srcs.map((e) =>
            `<button class="src" data-doc="${esc(e.doc_id)}">${esc(e.doc_id)} v${esc(e.doc_version)}${e.page ? " · p" + esc(e.page) : ""}</button>`).join("")}</div>` : ""}
          ${showAck && isOpen ? `<label class="ack"><input type="checkbox" data-ack="${esc(k)}" ${ui.acked.has(k) ? "checked" : ""}> I have reviewed this finding</label>` : ""}
        </div>
      </div>`;
    }).join("");

    const hiddenPass = findings.length - visible.length;

    $app.innerHTML = `
      <div class="crumb"><a href="#/">Transactions</a> / ${esc(d.transaction_id)}</div>
      <div class="card head-card">
        <div class="head-top">
          <div>
            <div class="row"><h1>${esc(d.transaction_id)}</h1>${badge(DECISION, dec.status)}${badge(RUN, d.status)}</div>
            <div class="muted small" style="margin-top:6px">Run <span class="mono">${esc(d.run_id)}</span> · rules ${esc(d.catalog_version)}</div>
          </div>
          <div class="row">
            <a class="btn" href="/api/runs/${esc(d.run_id)}/report?tenant=${TENANT}" target="_blank" rel="noopener">${ICON.report} Report</a>
            ${d.status !== "superseded" && d.status !== "approved" ? `<button class="btn" id="rev">${ICON.upload} Upload revision</button>` : ""}
          </div>
        </div>
        <div class="facts">
          <div class="fact"><div class="k">Supplier</div><div class="v">${esc(d.supplier_id || "—")}</div></div>
          <div class="fact"><div class="k">Approved PO</div><div class="v">${esc(d.po_number || "—")}</div></div>
          <div class="fact"><div class="k">Invoice</div><div class="v">${esc(d.invoice_number || "—")}</div></div>
          <div class="fact"><div class="k">Invoice total</div><div class="v">${fmtMoney(d.amount, d.currency)}</div></div>
          <div class="fact"><div class="k">Checked</div><div class="v">${fmtTime(d.created_at)}</div></div>
        </div>
      </div>

      ${banner}

      <div class="split">
        <div class="card">
          <div class="card-h">
            <h2>Findings</h2>
            <div class="seg">
              <button data-all="0" class="${ui.showAll ? "" : "on"}">Open (${open.length})</button>
              <button data-all="1" class="${ui.showAll ? "on" : ""}">All checks (${findings.length})</button>
            </div>
          </div>
          ${findingHtml || `<div class="empty" style="padding:32px"><b>No open findings.</b><br><span class="small">Every evaluated rule passed.</span></div>`}
          ${!ui.showAll && hiddenPass ? `<div class="pass-note">${hiddenPass} passed or informational checks hidden · <a href="#" id="showall">show all</a></div>` : ""}
        </div>

        <div class="card sticky" id="viewer"></div>
      </div>

      ${d.resolution.tasks.length ? `<div class="card" style="margin-top:16px">
        <div class="card-h"><h2>Resolution</h2><span class="muted small">${d.resolution.open_tasks} open · drafts are never sent automatically</span></div>
        <div class="resolve" id="resolution"></div>
      </div>` : ""}

      <div class="grid-3">
        <div class="card">
          <div class="card-h"><h2>Decision</h2></div>
          <div class="card-b" id="review"></div>
        </div>
        <div class="card">
          <div class="card-h"><h2>Independent verification</h2></div>
          <div class="card-b" id="checklist"></div>
        </div>
        <div class="card">
          <div class="card-h"><h2>Versions &amp; audit</h2></div>
          <div class="card-b" id="history"></div>
        </div>
      </div>`;

    renderViewer(d, docWithIssue, findings);
    renderReview(d, open, key);
    renderChecklist(d);
    renderHistory(d);
    renderResolution(d);

    // events
    $app.querySelectorAll(".seg button").forEach((b) => (b.onclick = () => { ui.showAll = b.dataset.all === "1"; renderRun(d); }));
    const sa = document.getElementById("showall"); if (sa) sa.onclick = (e) => { e.preventDefault(); ui.showAll = true; renderRun(d); };
    $app.querySelectorAll(".finding").forEach((el) => (el.onclick = (e) => {
      if (e.target.closest("input,label")) return;
      const btn = e.target.closest(".src");
      ui.selected = el.dataset.key;
      ui.doc = btn ? btn.dataset.doc : (el.dataset.doc || ui.doc);
      $app.querySelectorAll(".finding.sel").forEach((x) => x.classList.remove("sel"));
      el.classList.add("sel");
      renderViewer(d, docWithIssue, findings);
    }));
    $app.querySelectorAll("input[data-ack]").forEach((cb) => (cb.onchange = () => {
      cb.checked ? ui.acked.add(cb.dataset.ack) : ui.acked.delete(cb.dataset.ack);
      renderReview(d, open, key);
    }));
    const rev = document.getElementById("rev"); if (rev) rev.onclick = () => pickFile(d.transaction_id);
  }

  // ---------------------------------------------------------------- evidence viewer
  const SHORT = { po: "PO", invoice: "Invoice", packing_list: "Packing list", bill_of_lading: "B/L", payment_instruction: "Payment instr." };
  const SKIP = new Set(["key", "label", "doc_id", "tenant_id", "doc_type", "version", "lines", "aliases", "file"]);
  const isSourced = (v) => v && typeof v === "object" && !Array.isArray(v) && ("value" in v || "source" in v || "confidence" in v);

  const firstPage = (ev) => { const p = ev.find((e) => e.page); return p ? `#page=${p.page}` : ""; };

  function renderViewer(d, docWithIssue, findings) {
    const $v = document.getElementById("viewer");
    if (!$v) return;
    if (!d.docs.length) { $v.innerHTML = '<div class="empty">No documents in this transaction.</div>'; return; }
    const doc = d.docs.find((x) => x.doc_id === ui.doc) || d.docs[0];
    const sel = findings.find((f) => `${f.rule_id}|${f.subject || ""}` === ui.selected);
    const ev = sel ? sel.evidence.filter((e) => e.doc_id === doc.doc_id) : [];
    const hl = new Set(ev.filter((e) => e.field).map((e) => e.field));
    const whole = ev.length > 0 && hl.size === 0;

    const tabs = d.docs.map((x) => `<button data-doc="${esc(x.doc_id)}" class="${x.doc_id === doc.doc_id ? "on" : ""}">
        ${esc(SHORT[x.key] || x.label)}${docWithIssue.has(x.doc_id) ? '<span class="dot" title="Has open findings"></span>' : ""}</button>`).join("");

    const fields = Object.entries(doc).filter(([k, v]) => !SKIP.has(k) && v !== null && v !== undefined).map(([k, v]) => {
      let val, field = k, meta = "";
      if (isSourced(v)) {
        val = fmtVal(v.value);
        field = v.source?.field || k;
        const conf = v.confidence;
        meta = [v.source?.page ? `p${v.source.page}` : "", conf != null ? `<span class="${conf < 0.8 ? "lowconf" : ""}">conf ${Number(conf).toFixed(2)}</span>` : ""].filter(Boolean).join(" · ");
      } else if (Array.isArray(v)) {
        val = v.length ? v.map(esc).join(", ") : '<span class="muted">—</span>';
      } else {
        val = fmtVal(v);
      }
      return `<div class="fld ${hl.has(field) ? "hl" : ""}" data-field="${esc(field)}">
        <div class="k">${esc(pretty(k))}</div><div class="v">${val}</div>${meta ? `<div class="c">${meta}</div>` : ""}</div>`;
    }).join("");

    const cols = [["qty", "Qty", true], ["unit", "Unit", false], ["unit_price", "Unit price", true], ["amount", "Amount", true]];
    const lines = (doc.lines || []);
    const lineRows = lines.map((l, i) => {
      const sku = l.sku || l.line_id || "?";
      const cells = cols.map(([c, , num]) => {
        const s = l[c];
        const f = (s && s.source && s.source.field) || `${sku}.${c}`;
        const lc = s && s.confidence != null && s.confidence < 0.8;
        return `<td class="${num ? "num" : ""} ${hl.has(f) ? "hl" : ""}" data-field="${esc(f)}">${s ? fmtVal(s.value) : "—"}${lc ? ' <span class="lowconf" title="Low extraction confidence">?</span>' : ""}</td>`;
      }).join("");
      return `<tr><td>${esc(l.line_id || i + 1)}</td><td class="mono">${esc(sku)}</td><td>${esc(l.description || "")}</td>${cells}</tr>`;
    }).join("");

    $v.innerHTML = `
      <div class="card-h"><h2>Evidence</h2><span class="muted small">${sel ? `Highlighting ${esc(sel.rule_id)}` : "Select a finding to highlight its source"}</span></div>
      <div class="doc-tabs">${tabs}</div>
      <div class="paper-wrap">
        <div class="paper ${whole ? "whole" : ""}">
          <div class="paper-h">
            <div class="t">${esc(doc.label)}</div>
            <div class="meta"><span class="mono">${esc(doc.doc_id)}</span><br>Version ${esc(doc.version || 1)}${doc.approved ? " · approved" : ""}</div>
          </div>
          ${doc.file ? `<div class="srcfile">${ICON.file}<span>Read from <b>${esc(doc.file.filename || "upload")}</b> · ${esc(READER[doc.file.reader] || doc.file.reader)}</span>
            <a href="/api/files/${esc(doc.file.sha256)}?tenant=${TENANT}${firstPage(ev)}" target="_blank" rel="noopener">Open original</a></div>` : ""}
          <div class="fields">${fields}</div>
          ${lines.length ? `<table class="lines"><thead><tr><th>#</th><th>SKU</th><th>Description</th>
            ${cols.map(([, label, num]) => `<th class="${num ? "num" : ""}">${label}</th>`).join("")}</tr></thead><tbody>${lineRows}</tbody></table>` : ""}
        </div>
      </div>`;

    $v.querySelectorAll(".doc-tabs button").forEach((b) => (b.onclick = () => { ui.doc = b.dataset.doc; renderViewer(d, docWithIssue, findings); }));
    const target = $v.querySelector(".hl");
    if (target) target.scrollIntoView({ block: "nearest" });
  }

  // ---------------------------------------------------------------- review (G02)
  function renderReview(d, open, key) {
    const $r = document.getElementById("review");
    const appr = d.approval;
    const steps = d.checklist || [];
    const stepsDone = steps.every((s) => s.done);
    const missingAck = appr.requires_ack.filter((k) => !ui.acked.has(k));

    const log = appr.reviews.length ? `<ul class="reviewlog">${appr.reviews.map((r) => `<li>
        <b>${esc({ approve: "Approved", reject: "Rejected", request_fix: "Fix requested" }[r.action] || r.action)}</b> by ${esc(r.reviewer)}
        <span class="muted small">· ${fmtTime(r.at)}</span>${r.note ? `<div class="muted small">${esc(r.note)}</div>` : ""}</li>`).join("")}</ul>` : "";

    if (!appr.can_review) {
      $r.innerHTML = (log || '<p class="muted">No review recorded.</p>') +
        (d.status === "superseded" ? '<p class="muted small" style="margin-top:10px">Superseded versions cannot be reviewed.</p>' : "");
      return;
    }

    const hints = [];
    if (appr.can_approve) {
      if (missingAck.length) hints.push(`Acknowledge ${missingAck.length} open finding${missingAck.length === 1 ? "" : "s"}`);
      if (steps.length && !stepsDone) hints.push("Complete the verification checklist");
      if (appr.requires_ack.length) hints.push("Explain in the note why the findings are acceptable");
    }

    $r.innerHTML = `
      ${appr.can_approve ? "" : `<div class="lock">${ICON.lock}<div><b>Approval locked.</b><br>
        Critical issues cannot be approved away. Request a fix from the supplier, then upload the corrected documents.</div></div>`}
      <label class="small muted" for="note" style="display:block;margin:${appr.can_approve ? "0" : "14px"} 0 6px">Note for the audit log</label>
      <textarea id="note" placeholder="${appr.can_approve ? "Why is this payment acceptable?" : "What must the supplier correct?"}"></textarea>
      ${hints.length ? `<ul class="small muted" style="margin:8px 0 0;padding-left:18px">${hints.map((h) => `<li>${esc(h)}</li>`).join("")}</ul>` : ""}
      <div class="actions">
        ${appr.can_approve ? `<button class="btn primary" id="approve" ${missingAck.length || (steps.length && !stepsDone) ? "disabled" : ""}>${ICON.ok} Approve for payment</button>` : ""}
        <button class="btn" id="fix">Request fix</button>
        <button class="btn danger" id="reject">Reject</button>
      </div>
      <p class="muted small" style="margin:10px 0 0">Approving records a decision for this document version only. TradeGuard never sends money or emails.</p>
      ${log ? `<div style="margin-top:14px">${log}</div>` : ""}`;

    const send = async (action) => {
      const who = reviewer();
      if (!who) { $reviewer.focus(); return toast("Enter your name in the Reviewer field first.", true); }
      const note = document.getElementById("note").value.trim();
      try {
        await api(`/api/runs/${encodeURIComponent(d.run_id)}/review`, {
          method: "POST", json: { action, reviewer: who, note, acknowledged: [...ui.acked] },
        });
        toast({ approve: "Approved.", reject: "Rejected.", request_fix: "Fix requested." }[action]);
        viewRun(d.run_id);
      } catch (e) { toast(e.message, true); }
    };
    const a = document.getElementById("approve"); if (a) a.onclick = () => send("approve");
    document.getElementById("fix").onclick = () => send("request_fix");
    document.getElementById("reject").onclick = () => send("reject");
  }

  const TSTAT = { open: "Open", requested: "Requested", resolved: "Resolved", waived: "Waived" };
  function renderResolution(d) {
    const $r = document.getElementById("resolution");
    if (!$r) return;
    const res = d.resolution;
    const editable = d.approval.can_review;
    const tasks = res.tasks.map((t, i) => `
      <div class="task">
        <span class="sev ${esc(t.severity)}"></span>
        <div>
          <div class="f-top"><span class="rule">${esc(t.rule_id)}</span><span class="owner">${esc(t.owner)}</span></div>
          <div class="t-act">${esc(t.action)}</div>
          <div class="muted small">${esc(t.detail)}${t.evidence ? ` · ${esc(t.evidence)}` : ""}</div>
          ${t.note ? `<div class="small" style="margin-top:4px">Note: ${esc(t.note)} <span class="muted">— ${esc(t.by || "")}</span></div>` : ""}
        </div>
        <div class="t-ctl">
          <select data-t="${i}" ${editable ? "" : "disabled"} aria-label="Task status">
            ${Object.entries(TSTAT).map(([k, v]) => `<option value="${k}" ${t.status === k ? "selected" : ""}
              ${k === "waived" && t.severity === "critical" ? "disabled" : ""}>${v}</option>`).join("")}
          </select>
          ${editable ? `<input data-n="${i}" placeholder="Note (needed to waive)">` : ""}
        </div>
      </div>`).join("");
    const drafts = res.drafts.map((dr, i) => `
      <div class="draft">
        <div class="row" style="justify-content:space-between"><div><div class="k">To</div><b>${esc(dr.to)}</b></div>
          <button class="btn" data-copy="${i}">Copy</button></div>
        <div class="k" style="margin-top:8px">Subject</div><div>${esc(dr.subject)}</div>
        <pre>${esc(dr.body)}</pre>
      </div>`).join("");
    $r.innerHTML = `<div class="tasks">${tasks}</div><div class="drafts">${drafts || '<p class="muted small">No external request needed: remaining tasks are internal.</p>'}</div>`;
    $r.querySelectorAll("button[data-copy]").forEach((b) => (b.onclick = async () => {
      const dr = res.drafts[+b.dataset.copy];
      try { await navigator.clipboard.writeText(`Subject: ${dr.subject}\n\n${dr.body}`); toast("Draft copied. Review it before sending."); }
      catch { toast("Copy not allowed by the browser; select the text instead.", true); }
    }));
    $r.querySelectorAll("select[data-t]").forEach((sel) => (sel.onchange = async () => {
      const t = res.tasks[+sel.dataset.t];
      const who = reviewer();
      if (!who) { sel.value = t.status; $reviewer.focus(); return toast("Enter your name in the Reviewer field first.", true); }
      const noteEl = $r.querySelector(`input[data-n="${sel.dataset.t}"]`);
      const note = noteEl ? noteEl.value.trim() : "";
      if (sel.value === "waived" && !note) { sel.value = t.status; noteEl && noteEl.focus(); return toast("Write the reason in the note field first, then choose Waived.", true); }
      try {
        await api(`/api/runs/${encodeURIComponent(d.run_id)}/tasks/${encodeURIComponent(t.task_id)}`,
          { method: "POST", json: { status: sel.value, note, by: who } });
        toast(`Task marked ${TSTAT[sel.value].toLowerCase()}.`);
        viewRun(d.run_id);
      } catch (e) { sel.value = t.status; toast(e.message, true); }
    }));
  }

  function renderChecklist(d) {
    const $c = document.getElementById("checklist");
    const steps = d.checklist || [];
    if (!steps.length) {
      $c.innerHTML = '<p class="muted" style="margin:0">No beneficiary issues. The payment goes to the verified account on file, so no callback is needed.</p>';
      return;
    }
    const editable = d.approval.can_review;
    const vb = d.verified_beneficiary;
    const onFile = vb ? `<div class="onfile"><div class="k">Verified on file</div>
        <div>${esc(vb.beneficiary_name)}</div>
        <div class="mono">${esc(vb.account_number)} · ${esc(vb.swift || "no SWIFT")}</div>
        <div class="muted small">${esc((vb.allowed_email_domains || []).join(", ") || "no email domain on file")}${vb.method ? " · " + esc(vb.method) : ""}</div></div>`
      : '<div class="onfile"><div class="k">Verified on file</div><div>No verified beneficiary for this supplier.</div></div>';
    $c.innerHTML = `
      ${onFile}
      <p class="small" style="margin:12px 0 8px">Bank details could not be confirmed. Call the supplier through the channel on file before anything is paid.</p>
      <ul class="checklist">${steps.map((s, i) => `<li>
        <input type="checkbox" data-i="${i}" ${s.done ? "checked" : ""} ${editable ? "" : "disabled"}>
        <div>${esc(s.step)}${s.done && s.by ? `<div class="by">Done by ${esc(s.by)} · ${fmtTime(s.at)}</div>` : ""}</div></li>`).join("")}</ul>`;
    $c.querySelectorAll("input[data-i]").forEach((cb) => (cb.onchange = async () => {
      const who = reviewer();
      if (cb.checked && !who) { cb.checked = false; $reviewer.focus(); return toast("Enter your name in the Reviewer field first.", true); }
      try {
        await api(`/api/runs/${encodeURIComponent(d.run_id)}/checklist/${cb.dataset.i}`, { method: "POST", json: { done: cb.checked, by: who } });
        const r = await api(`/api/runs/${encodeURIComponent(d.run_id)}`);
        renderChecklist(r);
        d.checklist = r.checklist;
        renderReview(r, null, null);
      } catch (e) { cb.checked = !cb.checked; toast(e.message, true); }
    }));
  }

  function renderHistory(d) {
    const $h = document.getElementById("history");
    const demo = DEMO_REVISIONS[d.transaction_id];
    const versions = d.history.map((h, i) => `<li>
        <div><b>v${d.history.length - i}</b> ${h.run_id === d.run_id ? '<span class="muted small">(this)</span>' : `<a href="#/run/${esc(h.run_id)}">open</a>`}
        <div class="muted small">${fmtTime(h.created_at)}</div></div>
        <div class="row">${badge(DECISION, h.decision)}${badge(RUN, h.status)}</div></li>`).join("");
    const trace = d.trace.map((s) => `<tr><td>${s.seq}</td><td>${esc(s.node)}</td><td>${esc(s.tool || "")}</td>
        <td>${s.ok ? "ok" : "fail"}</td><td>${s.duration_ms ?? ""}</td><td>${esc((s.detail || "").split("\n")[0])}</td></tr>`).join("");
    $h.innerHTML = `
      <ul class="versions">${versions}</ul>
      ${demo && d.status !== "superseded" && d.decision?.status !== "ready_for_approval" ? `<p class="small" style="margin:12px 0 0">Demo:
        <a href="/api/demo/fixtures/${esc(demo)}" download>download the corrected documents</a>, then use <b>Upload revision</b>.</p>` : ""}
      ${DEMO_PDF_REVISIONS[d.transaction_id] && d.status !== "superseded" && d.decision?.status !== "ready_for_approval" ? `<p class="small" style="margin:12px 0 0">Demo:
        use <b>Upload revision</b> and pick the 3 PDFs in <code>${esc(DEMO_PDF_REVISIONS[d.transaction_id])}</code>.</p>` : ""}
      <details class="trace" style="margin-top:14px"><summary>Agent trace (${d.trace.length} steps)</summary>
        <table><tbody>${trace}</tbody></table></details>`;
  }

  // ---------------------------------------------------------------- router
  function fail(e) {
    $app.innerHTML = `<div class="card empty"><h2>Something went wrong</h2><p>${esc(e.message)}</p><a class="btn" href="#/">Back to transactions</a></div>`;
  }
  function route() {
    const m = location.hash.match(/^#\/run\/([\w-]+)/);
    if (m) viewRun(m[1]); else viewList();
    window.scrollTo(0, 0);
  }
  window.addEventListener("hashchange", route);
  route();
})();
