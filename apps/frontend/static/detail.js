/* TradeGuard AI UI V2 — Transaction Detail view (#/run/<run_id>). */
(() => {
  "use strict";

  const ICON = {
    back: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><line x1="19" y1="12" x2="5" y2="12"/><polyline points="12 19 5 12 12 5"/></svg>',
    warn: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
    ext: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>',
    copy: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
    check: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>',
    chevronDown: '<svg class="icon disclosure-chevron" viewBox="0 0 24 24" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>'
  };

  const DOC_SKIP = new Set(["key", "label", "doc_id", "tenant_id", "doc_type", "version", "lines", "aliases", "file"]);
  const SEV_ORDER = { critical: 0, major: 1, minor: 2, info: 3 };
  const isSourced = (v) => v && typeof v === "object" && !Array.isArray(v) && ("value" in v || "source" in v || "confidence" in v);
  const fKey = (f) => `${f.rule_id}|${f.subject || ""}`;

  const ui = {
    runId: null,
    activeTab: "findings",
    showAll: false,
    selected: null,
    docId: null,
    acked: new Set(),
    data: null,
    harness: null,
    harnessErr: null,
    app: null
  };

  function docTabLabel(doc) {
    const t = window.NC_I18N.t;
    const map = {
      po: t("tabPo"),
      invoice: t("tabInvoice"),
      packing_list: t("tabPacking"),
      bill_of_lading: t("tabBl"),
      payment_instruction: t("tabPayment")
    };
    return map[doc.key] || doc.label || doc.doc_id;
  }

  function renderLoading(app) {
    app.innerHTML = `
      <a class="crumb" href="#/">${ICON.back}<span>${window.NC_API.esc(window.NC_I18N.t("backDash"))}</span></a>
      <section class="card"><div class="skeleton-list" aria-busy="true">
        <div class="skeleton-row"></div><div class="skeleton-row"></div><div class="skeleton-row"></div>
      </div></section>`;
  }

  function renderError(app, runId, err) {
    const { esc } = window.NC_API;
    const t = window.NC_I18N.t;
    app.innerHTML = `
      <a class="crumb" href="#/">${ICON.back}<span>${esc(t("backDash"))}</span></a>
      <section class="card state-panel">
        <div class="notice notice-bad" role="status">
          <div class="notice-body">
            <span class="notice-title">${esc(t("errorTitle"))}</span>
            <span class="mono">${esc(err && err.message ? err.message : runId)}</span>
          </div>
          <button id="retryDetailBtn" class="btn btn-sm" type="button">${esc(t("retryBtn"))}</button>
        </div>
      </section>`;
    document.getElementById("retryDetailBtn")?.addEventListener("click", () => render(app, runId));
  }

  function evaluateApprovalState(d) {
    const { state } = window.NC_API;
    const t = window.NC_I18N.t;
    const appr = d.approval || {};
    const readiness = String(d.readiness_status || appr.readiness_status || "NOT_ASSESSED").toUpperCase();
    const role = (state.role || "finance_manager").toLowerCase();
    const reviewer = (state.reviewer || "").trim().toLowerCase();
    const activeSteps = appr.active_approval_steps || [];
    const reqTwo = Boolean(d.requires_two_level || appr.requires_two_level);
    const steps = d.checklist || [];
    const stepsDone = steps.every((s) => s.done);
    const missingAck = (appr.requires_ack || []).filter((k) => !ui.acked.has(k));

    if (d.status === "superseded") return { can: false, cls: "notice-warn", reason: t("reasonSuperseded") };
    if (!appr.can_review) return { can: false, cls: "notice-info", reason: t("reasonDecided") };
    if (readiness === "BLOCKED" || appr.block_reason === "critical_finding_open") {
      return { can: false, cls: "notice-bad", reason: t("reasonBlocked") };
    }
    if (readiness === "NOT_ASSESSED") return { can: false, cls: "notice-bad", reason: t("reasonNotAssessed") };
    // Server gate is the authority (S2-04): a note/ack is not a waiver; V2 runs need READY.
    if (appr.block_reason === "needs_waiver") return { can: false, cls: "notice-warn", reason: t("reasonNeedWaiver") };
    if (["not_ready", "stale_context", "not_assessed"].includes(appr.block_reason)) {
      return { can: false, cls: "notice-bad", reason: appr.block_detail || t("reasonNotAssessed") };
    }
    if (role === "ap") return { can: false, cls: "notice-warn", reason: t("reasonAp") };
    if (role === "controller") return { can: false, cls: "notice-warn", reason: t("reasonController") };

    if (reqTwo && activeSteps.length === 1) {
      if (role !== "cfo") return { can: false, cls: "notice-warn", reason: t("reasonNeedCfoStep2") };
      const step1Actor = String(activeSteps[0].actor_id || "").trim().toLowerCase();
      if (!reviewer) return { can: false, cls: "notice-warn", reason: t("reasonNeedReviewer") };
      if (step1Actor && reviewer === step1Actor) {
        return { can: false, cls: "notice-warn", reason: t("reasonSameActor") };
      }
    } else if (!reqTwo && role === "finance_manager" && appr.block_reason === "amount_limit_exceeded") {
      return { can: false, cls: "notice-warn", reason: t("reasonLimitExceeded") };
    }

    if (!reviewer) return { can: false, cls: "notice-warn", reason: t("reasonNeedReviewer") };
    if (missingAck.length) return { can: false, cls: "notice-warn", reason: `${t("reasonNeedAck")} (${missingAck.length})` };
    if (steps.length && !stepsDone) return { can: false, cls: "notice-warn", reason: t("reasonNeedChecklist") };

    if (reqTwo && activeSteps.length === 0) return { can: true, cls: "notice-ok", reason: t("reasonEligibleStep1") };
    if (reqTwo && activeSteps.length === 1) return { can: true, cls: "notice-ok", reason: t("reasonEligibleStep2") };
    return { can: true, cls: "notice-ok", reason: t("reasonEligible1") };
  }

  function renderViewer(d, docWithIssue, findings, shouldScroll = false) {
    const { esc, fmtVal, prettyKey, TENANT } = window.NC_API;
    const t = window.NC_I18N.t;
    const el = document.getElementById("viewer");
    if (!el) return;
    const docs = d.docs || [];
    if (!docs.length) {
      el.innerHTML = `<div class="card-head"><h2>${esc(t("evidenceTitle"))}</h2></div><div class="state-panel"><p class="muted">${esc(t("noDocs"))}</p></div>`;
      return;
    }

    const doc = docs.find((x) => x.doc_id === ui.docId) || docs[0];
    const sel = findings.find((f) => fKey(f) === ui.selected);
    const ev = sel ? (sel.evidence || []).filter((e) => e.doc_id === doc.doc_id) : [];
    const hl = new Set(ev.filter((e) => e.field).map((e) => e.field));
    const whole = ev.length > 0 && hl.size === 0;
    const pageHash = (() => { const p = ev.find((e) => e.page); return p ? `#page=${encodeURIComponent(p.page)}` : ""; })();

    const tabsHtml = docs.map((x) => `
      <button class="doc-tab" role="tab" type="button" data-doc="${esc(x.doc_id)}" aria-selected="${x.doc_id === doc.doc_id}">
        <span>${esc(docTabLabel(x))}</span>${docWithIssue.has(x.doc_id) ? '<span class="tab-dot" aria-hidden="true"></span>' : ""}
      </button>`).join("");

    const fieldsHtml = Object.entries(doc)
      .filter(([k, v]) => !DOC_SKIP.has(k) && v !== null && v !== undefined)
      .map(([k, v]) => {
        let valHtml = "";
        let fieldName = k;
        let meta = "";
        if (isSourced(v)) {
          valHtml = fmtVal(v.value);
          fieldName = (v.source && v.source.field) || k;
          const conf = v.confidence;
          meta = [
            v.source && v.source.page ? `p${esc(v.source.page)}` : "",
            conf != null ? `<span class="${conf < 0.8 ? "lowconf" : ""}">OCR ${Math.round(Number(conf) * 100)}%</span>` : ""
          ].filter(Boolean).join(" · ");
        } else if (Array.isArray(v)) {
          valHtml = v.length ? v.map(esc).join(", ") : '<span class="muted">—</span>';
        } else {
          valHtml = fmtVal(v);
        }
        return `
          <div class="doc-field ${hl.has(fieldName) ? "is-hl" : ""}" data-field="${esc(fieldName)}">
            <div class="doc-field-k">${esc(prettyKey(k))}</div>
            <div class="doc-field-v">${valHtml}</div>
            ${meta ? `<div class="doc-field-c">${meta}</div>` : ""}
          </div>`;
      }).join("");

    const cols = [
      ["qty", t("colQty"), true],
      ["unit", t("colUnit"), false],
      ["unit_price", t("colUnitPrice"), true],
      ["amount", t("colLineAmount"), true]
    ];
    const lines = doc.lines || [];
    const linesHtml = lines.length ? `
      <div class="lines-wrap">
        <table class="lines-table">
          <thead><tr><th>#</th><th>SKU</th><th>${esc(t("colDesc"))}</th>${cols.map(([, lbl, num]) => `<th class="${num ? "num" : ""}">${esc(lbl)}</th>`).join("")}</tr></thead>
          <tbody>
            ${lines.map((l, idx) => {
              const sku = l.sku || l.line_id || "?";
              const cells = cols.map(([c, , num]) => {
                const s = l[c];
                const f = (s && s.source && s.source.field) || `${sku}.${c}`;
                return `<td class="${num ? "num" : ""} ${hl.has(f) ? "is-hl" : ""}">${s ? fmtVal(s.value) : "—"}</td>`;
              }).join("");
              return `<tr><td>${esc(l.line_id || idx + 1)}</td><td class="mono">${esc(sku)}</td><td>${esc(l.description || "")}</td>${cells}</tr>`;
            }).join("")}
          </tbody>
        </table>
      </div>` : "";

    const pdfHref = doc.file && doc.file.sha256
      ? `/api/files/${encodeURIComponent(doc.file.sha256)}?tenant=${encodeURIComponent(TENANT)}${pageHash}`
      : null;

    el.innerHTML = `
      <div class="card-head">
        <h2>${esc(t("evidenceTitle"))}</h2>
        ${pdfHref ? `<a class="btn btn-sm" href="${pdfHref}" target="_blank" rel="noopener">${ICON.ext}<span>${esc(t("openPdf"))}</span></a>` : ""}
      </div>
      <div class="doc-tabs" role="tablist">${tabsHtml}</div>
      <div class="paper-stage">
        <div class="paper ${whole ? "is-whole" : ""}">
          <div class="paper-head">
            <h3>${esc(doc.label || doc.doc_id)}</h3>
            <span class="mono small muted">${esc(doc.doc_id)} · v${esc(doc.version || 1)}</span>
          </div>
          ${doc.file ? `<div class="source-file-bar"><span class="mono">${esc(doc.file.filename || "upload")}</span><span class="small muted">${esc(doc.file.reader || "")}</span></div>` : ""}
          <div class="doc-fields">${fieldsHtml}</div>
          ${linesHtml}
        </div>
      </div>`;

    el.querySelectorAll(".doc-tabs button").forEach((b) => {
      b.addEventListener("click", () => {
        ui.docId = b.dataset.doc;
        renderViewer(d, docWithIssue, findings, false);
      });
    });

    if (shouldScroll) {
      const target = el.querySelector(".doc-field.is-hl, .lines-table td.is-hl, .paper.is-whole") || el.querySelector(".paper");
      if (target) {
        if (el.scrollHeight > el.clientHeight + 2) {
          const elRect = el.getBoundingClientRect();
          const targetRect = target.getBoundingClientRect();
          const nextTop = el.scrollTop + (targetRect.top - elRect.top) - (el.clientHeight / 2) + (targetRect.height / 2);
          el.scrollTo({ top: Math.max(0, nextTop), behavior: "smooth" });
        } else {
          target.scrollIntoView({ behavior: "smooth", block: "center" });
        }
        target.classList.remove("highlight-pulse");
        void target.offsetWidth;
        target.classList.add("highlight-pulse");
      }
    }
  }

  function renderResolution(d) {
    const { esc, fmtTime, request, state, toast } = window.NC_API;
    const t = window.NC_I18N.t;
    const res = d.resolution || { tasks: [], drafts: [] };
    const editable = Boolean(d.approval && d.approval.can_review);
    const steps = d.checklist || [];
    const vb = d.verified_beneficiary;

    const taskEl = document.getElementById("nextStepsBlock");
    if (taskEl) {
      const taskStatuses = [
        ["open", t("taskOpen")],
        ["requested", t("taskRequested")],
        ["resolved", t("taskResolved")],
        ["waived", t("taskWaived")]
      ];
      const tasksHtml = (res.tasks || []).length ? `
        <ul class="task-list">
          ${res.tasks.map((tk, idx) => `
            <li class="task-row">
              <div class="task-main">
                <div><span class="owner-pill">${esc(tk.owner || "AP")}</span><span class="rule-code">${esc(tk.rule_id)}</span></div>
                <div class="tx-primary">${esc(tk.action)}</div>
                ${tk.note ? `<div class="tx-sub">${esc(tk.note)}${tk.by ? ` — ${esc(tk.by)}` : ""}</div>` : ""}
              </div>
              <div class="task-ctl">
                <select class="select" data-task-idx="${idx}" ${editable ? "" : "disabled"} aria-label="Task status">
                  ${taskStatuses.map(([k, lbl]) => `<option value="${k}" ${tk.status === k ? "selected" : ""} ${k === "waived" && tk.severity === "critical" ? "disabled" : ""}>${esc(lbl)}</option>`).join("")}
                </select>
                ${editable ? `<input class="input" data-task-note="${idx}" type="text" placeholder="${esc(t("waiveNotePlaceholder"))}">` : ""}
              </div>
            </li>`).join("")}
        </ul>` : `<p class="small muted">${esc(t("noTasks"))}</p>`;

      const onFileHtml = vb
        ? `<div class="onfile-box"><strong>${esc(t("onFileTitle"))}:</strong> ${esc(vb.beneficiary_name || "")} · <span class="mono">${esc(vb.account_number || "—")}</span>${vb.swift ? ` · <span class="mono">${esc(vb.swift)}</span>` : ""}</div>`
        : "";

      const checklistHtml = steps.length ? `
        ${onFileHtml}
        <ul class="checklist">
          ${steps.map((s, idx) => `
            <li>
              <input id="cb-${idx}" type="checkbox" data-cb-idx="${idx}" ${s.done ? "checked" : ""} ${editable ? "" : "disabled"}>
              <label for="cb-${idx}">${esc(s.step)}${s.done && s.by ? `<div class="small muted">${esc(s.by)} · ${esc(fmtTime(s.at))}</div>` : ""}</label>
            </li>`).join("")}
        </ul>` : `<p class="small muted">${esc(t("noCallback"))}</p>`;

      taskEl.innerHTML = `
        <div class="card-head">
          <h2>${esc(t("nextStepsTitle"))}</h2>
          <span class="badge badge-neutral">${(res.tasks || []).length} ${esc(t("tasksCount"))}</span>
        </div>
        <div class="card-body">
          ${tasksHtml}
          <h3 class="sub-heading">${esc(t("callbackTitle"))}</h3>
          <div style="margin-top:8px">${checklistHtml}</div>
        </div>`;

      taskEl.querySelectorAll("select[data-task-idx]").forEach((sel) => {
        sel.addEventListener("change", async () => {
          const tk = res.tasks[Number(sel.dataset.taskIdx)];
          const who = (state.reviewer || "").trim();
          if (!who) { sel.value = tk.status; toast(t("needReviewer"), true); return; }
          const noteEl = taskEl.querySelector(`input[data-task-note="${sel.dataset.taskIdx}"]`);
          const note = noteEl ? noteEl.value.trim() : "";
          if (sel.value === "waived" && !note) { sel.value = tk.status; toast(t("needNoteForWaive"), true); return; }
          try {
            await request(`/api/runs/${encodeURIComponent(d.run_id)}/tasks/${encodeURIComponent(tk.task_id)}`, {
              method: "POST",
              json: { status: sel.value, note, by: who }
            });
            render(ui.app, d.run_id);
          } catch (e) {
            sel.value = tk.status;
            toast(e.message, true);
          }
        });
      });

      taskEl.querySelectorAll("input[data-cb-idx]").forEach((cb) => {
        cb.addEventListener("change", async () => {
          const who = (state.reviewer || "").trim();
          if (cb.checked && !who) { cb.checked = false; toast(t("needReviewer"), true); return; }
          try {
            await request(`/api/runs/${encodeURIComponent(d.run_id)}/checklist/${encodeURIComponent(cb.dataset.cbIdx)}`, {
              method: "POST",
              json: { done: cb.checked, by: who }
            });
            render(ui.app, d.run_id);
          } catch (e) {
            cb.checked = !cb.checked;
            toast(e.message, true);
          }
        });
      });
    }

    const draftEl = document.getElementById("draftBlock");
    if (draftEl) {
      const drafts = res.drafts || [];
      draftEl.innerHTML = `
        <div class="card-head">
          <div class="card-title-group">
            <h2>${esc(t("draftTitle"))}</h2>
            <span class="badge badge-neutral">${esc(t("copyOnlyBadge"))}</span>
          </div>
        </div>
        <div class="card-body">
          ${drafts.length ? drafts.map((dr, idx) => `
            <div class="draft-box">
              <div class="draft-head">
                <div class="small">
                  <p><strong>${esc(t("draftTo"))}</strong> <span class="mono">${esc(dr.to)}</span></p>
                  <p><strong>${esc(t("draftSubject"))}</strong> ${esc(dr.subject)}</p>
                </div>
                <button class="btn btn-sm" type="button" data-copy-draft="${idx}">${ICON.copy}<span>${esc(t("copyDraft"))}</span></button>
              </div>
              <pre class="draft-pre">${esc(dr.body)}</pre>
            </div>`).join("") : `<p class="small muted">${esc(t("noDrafts"))}</p>`}
        </div>`;

      draftEl.querySelectorAll("button[data-copy-draft]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const dr = drafts[Number(btn.dataset.copyDraft)];
          const text = `To: ${dr.to}\nSubject: ${dr.subject}\n\n${dr.body}`;
          try {
            await navigator.clipboard.writeText(text);
            toast(t("draftCopied"));
          } catch {
            toast(t("copyFailed"), true);
          }
        });
      });
    }
  }

  function renderHarnessAndTech(d, h, errMsg = null) {
    const { esc, fmtClock, shortHash, badgeExecution, badgeApproval, badgeAgentMode } = window.NC_API;
    const t = window.NC_I18N.t;
    const el = document.getElementById("harnessBlock");
    if (el) {
      if (errMsg || !h) {
        el.innerHTML = `
          <div class="card-head"><h2>${esc(t("harnessTitle"))}</h2></div>
          <div class="card-body">
            <div class="notice notice-bad" role="status">
              <div class="notice-body">
                <span class="notice-title">${esc(t("errorTitle"))}</span>
                <span class="mono">${esc(errMsg || "/harness")}</span>
              </div>
            </div>
          </div>`;
      } else {
        const budget = h.budget || {};
        const lim = budget.limits || { max_steps: 12, max_tool_calls: 20, max_cost_usd: 0.5, max_wall_time_sec: 60 };
        const used = budget.used || { steps: 0, tool_calls: 0, cost_usd: 0, wall_time_sec: 0 };
        const pct = (u, m) => {
          const num = Number(u);
          const den = Number(m);
          if (!Number.isFinite(num) || !Number.isFinite(den) || den <= 0) return 0;
          return Math.min(100, Math.max(0, Math.round((num / den) * 100)));
        };
        const fillCls = (p) => (p >= 90 ? "is-bad" : p >= 70 ? "is-warn" : "");

        const meters = [
          [t("meterSteps"), `${used.steps ?? 0} / ${lim.max_steps ?? 12}`, pct(used.steps, lim.max_steps)],
          [t("meterTools"), `${used.tool_calls ?? 0} / ${lim.max_tool_calls ?? 20}`, pct(used.tool_calls, lim.max_tool_calls)],
          [t("meterCost"), `$${Number(used.cost_usd || 0).toFixed(2)} / $${Number(lim.max_cost_usd || 0.5).toFixed(2)}`, pct(used.cost_usd, lim.max_cost_usd)],
          [t("meterTime"), `${Number(used.wall_time_sec || 0).toFixed(1)}s / ${lim.max_wall_time_sec ?? 60}s`, pct(used.wall_time_sec, lim.max_wall_time_sec)]
        ];

        const events = (h && h.harness_audit) || [];
        const rowsHtml = events.map((ev) => {
          const isGuard = ev.event_type === "guardrail_alert" || ev.reason_code === "prompt_injection_detected";
          const resBadge = isGuard
            ? `<span class="badge badge-warn">${esc(t("allowedWarn"))}</span>`
            : ev.allowed === false
              ? `<span class="badge badge-bad">${esc(t("allowedDeny"))}</span>`
              : `<span class="badge badge-ok">${esc(t("allowedOk"))}</span>`;
          const detailParts = [ev.reason_code];
          if (ev.detail && typeof ev.detail === "object") {
            const summary = Object.entries(ev.detail)
              .filter(([, v]) => v !== null && v !== undefined && v !== "")
              .slice(0, 3)
              .map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`)
              .join(" · ");
            if (summary) detailParts.push(summary);
          }
          return `
            <tr>
              <td class="mono" data-label="${esc(t("colTime"))}">${esc(fmtClock(ev.at))}</td>
              <td class="mono" data-label="${esc(t("colPrincipal"))}">${esc(ev.principal_type || "agent")}${ev.role ? `/${esc(ev.role)}` : ""}</td>
              <td class="mono" data-label="${esc(t("colTool"))}">${esc(ev.tool_name || ev.event_type || "—")}</td>
              <td data-label="${esc(t("colResult"))}">${resBadge}</td>
              <td data-label="${esc(t("colDetail"))}">${esc(detailParts.filter(Boolean).join(" · "))}</td>
            </tr>`;
        }).join("");

        el.innerHTML = `
          <div class="card-head">
            <div class="card-title-group">
              <h2>${esc(t("harnessTitle"))}</h2>
              <span class="rule-code">${esc((h && h.run_id) || "")}</span>
            </div>
            <div class="action-row">
              ${d.is_v2 || d.agent ? badgeAgentMode(d.agent) : ""}
              <span class="badge ${(h && h.blocked_calls) ? "badge-bad" : "badge-neutral"}">${Number((h && h.blocked_calls) || 0)} ${esc(t("blockedLabel"))}</span>
              <span class="badge ${(h && h.guardrail_alerts) ? "badge-warn" : "badge-neutral"}">${Number((h && h.guardrail_alerts) || 0)} ${esc(t("guardrailLabel"))}</span>
            </div>
          </div>
          <div class="card-body">
            <div class="budget-grid">
              ${meters.map(([lbl, val, p]) => `
                <div class="meter-box">
                  <div class="meter-top"><span>${esc(lbl)}</span><strong class="mono">${esc(val)}</strong></div>
                  <div class="meter-track"><div class="meter-fill ${fillCls(p)}" style="width:${p}%"></div></div>
                </div>`).join("")}
            </div>
            <h3 class="sub-heading">${esc(t("auditTitle"))}</h3>
            ${events.length ? `
              <table class="audit-table" style="margin-top:10px">
                <thead><tr>
                  <th>${esc(t("colTime"))}</th><th>${esc(t("colPrincipal"))}</th><th>${esc(t("colTool"))}</th>
                  <th>${esc(t("colResult"))}</th><th>${esc(t("colDetail"))}</th>
                </tr></thead>
                <tbody>${rowsHtml}</tbody>
              </table>` : `<p class="small muted" style="margin-top:8px">${esc(t("noAudit"))}</p>`}
          </div>`;
      }
    }

    const techEl = document.getElementById("techMetaBlock");
    if (techEl) {
      const appr = d.approval || {};
      const reqTwo = Boolean(d.requires_two_level || appr.requires_two_level);
      const piDoc = (d.docs || []).find((x) => x.key === "payment_instruction") || {};
      const acctVal = (piDoc.account_number && piDoc.account_number.value) || (d.verified_beneficiary && d.verified_beneficiary.account_number) || "—";
      const swiftVal = (piDoc.swift && piDoc.swift.value) || (d.verified_beneficiary && d.verified_beneficiary.swift) || "—";
      const history = d.history || [];
      const versionsHtml = history.map((item, i) => `
        <li>
          <span><strong>v${history.length - i}</strong> · ${item.run_id === d.run_id ? `<span class="small muted">${esc(t("thisVersion"))}</span>` : `<a href="#/run/${encodeURIComponent(item.run_id)}">${esc(t("openDetail"))}</a>`}</span>
          ${badgeApproval(item.status)}
        </li>`).join("");

      techEl.innerHTML = `
        <div class="card-head">
          <h2>${esc(t("techInfoTitle"))}</h2>
        </div>
        <div class="card-body">
          <div class="facts-grid">
            <div><div class="fact-k">${esc(t("lblExecution"))}</div><div class="fact-v">${badgeExecution(d.execution_status)}</div></div>
            <div><div class="fact-k">${esc(t("lblSnapshot"))}</div><div class="fact-v mono" title="${esc(d.context_hash || "")}">${esc(shortHash(d.context_hash))}</div></div>
            <div><div class="fact-k">${esc(t("factThreshold"))}</div><div class="fact-v">${esc(reqTwo ? t("twoLevelShort") : t("oneLevelShort"))}</div></div>
            <div><div class="fact-k">${esc(t("factAccount"))}</div><div class="fact-v mono">${esc(acctVal)}</div></div>
            <div><div class="fact-k">SWIFT</div><div class="fact-v mono">${esc(swiftVal)}</div></div>
            ${d.po_number ? `<div><div class="fact-k">PO</div><div class="fact-v mono">${esc(d.po_number)}</div></div>` : ""}
          </div>
          ${versionsHtml ? `<h3 class="sub-heading">${esc(t("versionTitle"))}</h3><ul class="version-list">${versionsHtml}</ul>` : ""}
        </div>`;
    }
  }

  function syncRoleControls() {
    if (!ui.data) return;
    const { state } = window.NC_API;
    const t = window.NC_I18N.t;
    const evalRes = evaluateApprovalState(ui.data);

    const approveBtn = document.getElementById("approveBtn");
    const reasonBox = document.getElementById("approveReason");
    if (approveBtn) approveBtn.disabled = !evalRes.can;
    if (reasonBox) {
      reasonBox.textContent = evalRes.reason;
      reasonBox.className = `notice ${evalRes.cls}`;
    }

    const trustedBtn = document.getElementById("trustedBtn");
    const trustedReason = document.getElementById("trustedReason");
    const trustedDetails = document.getElementById("trustedDetails");
    const isController = (state.role || "").toLowerCase() === "controller";
    if (trustedBtn) trustedBtn.disabled = !isController;
    if (trustedReason) trustedReason.textContent = isController ? t("trustedReady") : t("trustedLocked");
    if (trustedDetails) trustedDetails.open = isController;
    document.querySelectorAll("[data-revoke-memory]").forEach((btn) => { btn.disabled = !isController; });
  }

  function renderSidebar(d, findings) {
    const { esc, fmtTime, shortHash, request, state, toast } = window.NC_API;
    const t = window.NC_I18N.t;
    const appr = d.approval || {};
    const activeSteps = appr.active_approval_steps || [];
    const reqTwo = Boolean(d.requires_two_level || appr.requires_two_level);
    const editable = Boolean(appr.can_review);
    const isController = (state.role || "").toLowerCase() === "controller";

    const stepsHtml = reqTwo ? `
      <div class="approval-steps">
        <div class="step-card ${activeSteps[0] ? "is-done" : "is-current"}">
          <div class="step-top">
            <span class="small muted">${esc(t("step1Title"))}</span>
            <span class="badge badge-xs ${activeSteps[0] ? "badge-ok" : "badge-brand"}">${esc(activeSteps[0] ? t("stepDone") : t("stepPending"))}</span>
          </div>
          <p class="tx-primary small">${activeSteps[0] ? `${esc(activeSteps[0].reviewer || activeSteps[0].actor_id)} (${esc(activeSteps[0].role)})` : "FM / CFO"}</p>
          ${activeSteps[0] ? `<p class="small muted mono">${esc(shortHash(activeSteps[0].context_hash))} · ${esc(fmtTime(activeSteps[0].created_at || activeSteps[0].at))}</p>` : ""}
        </div>
        <div class="step-card ${activeSteps[1] ? "is-done" : activeSteps[0] ? "is-current" : ""}">
          <div class="step-top">
            <span class="small muted">${esc(t("step2Title"))}</span>
            <span class="badge badge-xs ${activeSteps[1] ? "badge-ok" : "badge-neutral"}">${esc(activeSteps[1] ? t("stepDone") : t("stepPending"))}</span>
          </div>
          <p class="tx-primary small">${activeSteps[1] ? `${esc(activeSteps[1].reviewer || activeSteps[1].actor_id)} (CFO)` : esc(t("needOtherCfo"))}</p>
          ${activeSteps[1] ? `<p class="small muted mono">${esc(shortHash(activeSteps[1].context_hash))} · ${esc(fmtTime(activeSteps[1].created_at || activeSteps[1].at))}</p>` : ""}
        </div>
      </div>` : "";

    const apprEl = document.getElementById("approvalBlock");
    if (apprEl) {
      apprEl.innerHTML = `
        <div class="card-head">
          <h2>${esc(t("approvalTitle"))}</h2>
          <span class="badge ${reqTwo ? "badge-brand" : "badge-neutral"}">${esc(reqTwo ? t("twoLevelShort") : t("oneLevelShort"))}</span>
        </div>
        <div class="card-body">
          ${stepsHtml}
          <div id="approveReason" class="notice notice-info" role="status"></div>
          <div class="form-stack">
            <div class="field-group">
              <label for="reviewNote">${esc(t("reviewNoteLabel"))}</label>
              <textarea id="reviewNote" class="textarea" rows="2" placeholder="${esc(t("reviewNotePlaceholder"))}" ${editable ? "" : "disabled"}></textarea>
            </div>
            <div class="decision-actions">
              <button id="approveBtn" class="btn btn-primary decision-primary" type="button" disabled>${esc(t("approveBtn"))}</button>
              <div class="decision-secondary">
                <button id="fixBtn" class="btn" type="button" ${editable ? "" : "disabled"}>${esc(t("requestFixBtn"))}</button>
                <button id="rejectBtn" class="btn btn-danger" type="button" ${editable ? "" : "disabled"}>${esc(t("rejectBtn"))}</button>
              </div>
            </div>
          </div>
        </div>`;

      const sendReview = async (action) => {
        const who = (state.reviewer || "").trim();
        if (!who) { toast(t("needReviewer"), true); return; }
        const note = (document.getElementById("reviewNote")?.value || "").trim();
        try {
          const rec = await request(`/api/runs/${encodeURIComponent(d.run_id)}/review`, {
            method: "POST",
            json: { action, reviewer: who, note, acknowledged: [...ui.acked] }
          });
          const msg = action === "approve"
            ? (rec.approval_status === "pending_second_approval" ? t("step1Toast") : t("approvedToast"))
            : action === "request_fix" ? t("fixToast") : t("rejectToast");
          toast(msg);
          render(ui.app, d.run_id);
        } catch (e) {
          toast(e.message, true);
        }
      };

      document.getElementById("approveBtn")?.addEventListener("click", () => sendReview("approve"));
      document.getElementById("fixBtn")?.addEventListener("click", () => sendReview("request_fix"));
      document.getElementById("rejectBtn")?.addEventListener("click", () => sendReview("reject"));
    }

    const sideEl = document.getElementById("controlsSide");
    if (sideEl) {
      const confs = d.trusted_confirmations || [];
      const fbs = d.review_feedback || [];
      const lessons = (d.experience_memory || []).filter((m) => m.status === "active");
      const findingOpts = findings.length
        ? findings.map((f) => `<option value="${esc(f.rule_id)}">${esc(f.rule_id)}${f.subject ? ` · ${esc(f.subject)}` : ""}</option>`).join("")
        : '<option value="GENERAL">GENERAL</option>';

      sideEl.innerHTML = `
        <details id="trustedDetails" class="card side-disclosure" ${isController ? "open" : ""}>
          <summary class="disclosure-summary">
            <span class="disclosure-title">${esc(t("trustedTitle"))}</span>
            <span class="disclosure-right">
              <span class="badge badge-xs badge-neutral">Controller</span>
              ${ICON.chevronDown}
            </span>
          </summary>
          <div class="card-body form-stack disclosure-body">
            <p id="trustedReason" class="small muted"></p>
            <div class="field-group">
              <label for="trustedField">${esc(t("trustedFieldLabel"))}</label>
              <select id="trustedField" class="select">
                <option value="account_number">${esc(t("fieldAccountNumber"))}</option>
                <option value="beneficiary_name">${esc(t("fieldBeneficiaryName"))}</option>
                <option value="swift">${esc(t("fieldSwift"))}</option>
              </select>
            </div>
            <div class="field-group">
              <label for="trustedReasonInput">${esc(t("trustedReasonLabel"))}</label>
              <input id="trustedReasonInput" class="input" type="text" placeholder="${esc(t("trustedReasonPlaceholder"))}">
            </div>
            <div class="field-group">
              <label for="trustedEvidence">${esc(t("trustedEvLabel"))}</label>
              <input id="trustedEvidence" class="input" type="text" placeholder="${esc(t("trustedEvPlaceholder"))}">
            </div>
            <button id="trustedBtn" class="btn btn-sm" type="button" disabled>${esc(t("confirmTrustedBtn"))}</button>
            ${confs.length ? `<ul class="mini-list">${confs.map((c) => `<li><span class="mono small">${esc(c.field_name)} · ${esc(c.evidence_ref || "")}</span><span class="badge badge-xs badge-ok">${esc(c.role)}</span></li>`).join("")}</ul>` : ""}
          </div>
        </details>

        <details id="waiverDetails" class="card side-disclosure" ${isController && (d.approval?.waivable_findings || []).length ? "open" : ""}>
          <summary class="disclosure-summary">
            <span class="disclosure-title">${esc(t("waiverTitle"))}</span>
            <span class="disclosure-right">
              <span class="badge badge-xs badge-neutral">Controller</span>
              ${ICON.chevronDown}
            </span>
          </summary>
          <div class="card-body form-stack disclosure-body">
            ${(d.approval?.waivable_findings || []).length ? `
            <div class="field-group">
              <label for="waiverFinding">${esc(t("waiverFindingLabel"))}</label>
              <select id="waiverFinding" class="select">${(d.approval.waivable_findings).map((k) => `<option value="${esc(k)}">${esc(k)}</option>`).join("")}</select>
            </div>
            <div class="field-group">
              <label for="waiverReason">${esc(t("trustedReasonLabel"))}</label>
              <input id="waiverReason" class="input" type="text">
            </div>
            <div class="field-group">
              <label for="waiverEvidence">${esc(t("trustedEvLabel"))}</label>
              <input id="waiverEvidence" class="input" type="text">
            </div>
            <button id="waiverBtn" class="btn btn-sm" type="button" ${isController ? "" : "disabled"}>${esc(t("waiverBtn"))}</button>` : `<p class="small muted">${esc(t("waiverNone"))}</p>`}
            ${(d.approval?.active_waivers || []).length ? `<ul class="mini-list">${d.approval.active_waivers.map((w) => `<li><span class="mono small">${esc(w.finding_key)} · ${esc(w.evidence_ref)}</span><span class="small muted">${esc(w.actor_id)} → ${esc(String(w.expires_at).slice(0, 10))}</span></li>`).join("")}</ul>` : ""}
          </div>
        </details>

        <details id="feedbackDetails" class="card side-disclosure">
          <summary class="disclosure-summary">
            <span class="disclosure-title">${esc(t("feedbackTitle"))}</span>
            <span class="disclosure-right">
              ${fbs.length ? `<span class="badge badge-xs badge-neutral">${fbs.length}</span>` : ""}
              ${ICON.chevronDown}
            </span>
          </summary>
          <div class="card-body form-stack disclosure-body">
            <div class="field-group">
              <label for="fbFinding">${esc(t("fbFindingLabel"))}</label>
              <select id="fbFinding" class="select">${findingOpts}</select>
            </div>
            <div class="field-group">
              <label for="fbVerdict">${esc(t("verdictLabel"))}</label>
              <select id="fbVerdict" class="select">
                <option value="true_positive">${esc(t("verdictTruePositive"))}</option>
                <option value="false_positive">${esc(t("verdictFalsePositive"))}</option>
                <option value="layout_correction">${esc(t("verdictLayoutFix"))}</option>
              </select>
            </div>
            <div class="field-group">
              <label for="fbNote">${esc(t("fbNoteLabel"))}</label>
              <input id="fbNote" class="input" type="text" placeholder="${esc(t("fbNotePlaceholder"))}">
            </div>
            <button id="fbBtn" class="btn btn-sm" type="button">${esc(t("submitFeedbackBtn"))}</button>
            ${fbs.length ? `<ul class="mini-list">${fbs.map((fb) => `<li><span class="mono small">${esc(fb.finding_id)} · ${esc(fb.verdict)}</span><span class="small muted">${esc(fb.reviewer || fb.actor_id || "")}</span></li>`).join("")}</ul>` : ""}
            ${lessons.length ? `<h3 class="sub-heading">${esc(t("memoryTitle"))}</h3>
            <ul class="mini-list">${lessons.map((m, i) => `<li><span class="small"><span class="mono">${esc(m.rule_id)}</span> · ${esc(m.lesson)}</span><button class="btn btn-sm" type="button" data-revoke-memory="${i}" ${isController ? "" : "disabled"}>${esc(t("memoryRevokeBtn"))}</button></li>`).join("")}</ul>` : ""}
          </div>
        </details>`;

      document.getElementById("trustedBtn")?.addEventListener("click", async () => {
        const who = (state.reviewer || "").trim();
        if (!who) { toast(t("needReviewer"), true); return; }
        const field_name = document.getElementById("trustedField")?.value || "account_number";
        const reason = (document.getElementById("trustedReasonInput")?.value || "").trim();
        const evidence_ref = (document.getElementById("trustedEvidence")?.value || "").trim();
        if (!reason || !evidence_ref) { toast(t("needTrustedFields"), true); return; }
        try {
          await request(`/api/runs/${encodeURIComponent(d.run_id)}/confirm-trusted-data`, {
            method: "POST",
            json: { field_name, reason, evidence_ref, reviewer: who }
          });
          toast(t("trustedSaved"));
          render(ui.app, d.run_id);
        } catch (e) {
          toast(e.message, true);
        }
      });

      document.getElementById("waiverBtn")?.addEventListener("click", async () => {
        const who = (state.reviewer || "").trim();
        if (!who) { toast(t("needReviewer"), true); return; }
        const finding_key = document.getElementById("waiverFinding")?.value || "";
        const reason = (document.getElementById("waiverReason")?.value || "").trim();
        const evidence_ref = (document.getElementById("waiverEvidence")?.value || "").trim();
        if (!reason || !evidence_ref) { toast(t("needTrustedFields"), true); return; }
        try {
          await request(`/api/runs/${encodeURIComponent(d.run_id)}/waivers`, {
            method: "POST",
            json: { finding_key, reason, evidence_ref, reviewer: who }
          });
          toast(t("waiverSaved"));
          render(ui.app, d.run_id);
        } catch (e) {
          toast(e.message, true);
        }
      });

      document.getElementById("fbBtn")?.addEventListener("click", async () => {
        const who = (state.reviewer || "").trim();
        if (!who) { toast(t("needReviewer"), true); return; }
        const finding_id = document.getElementById("fbFinding")?.value || "GENERAL";
        const verdict = document.getElementById("fbVerdict")?.value || "true_positive";
        const note = (document.getElementById("fbNote")?.value || "").trim();
        try {
          const fb = await request(`/api/runs/${encodeURIComponent(d.run_id)}/feedback`, {
            method: "POST",
            json: { finding_id, verdict, note, reviewer: who }
          });
          toast([t("feedbackSaved"), note ? t(fb.memory?.saved ? "memorySaved" : "memoryNotSaved") : ""].join(" ").trim());
          render(ui.app, d.run_id);
        } catch (e) {
          toast(e.message, true);
        }
      });

      sideEl.querySelectorAll("[data-revoke-memory]").forEach((btn) => btn.addEventListener("click", async () => {
        const who = (state.reviewer || "").trim();
        if (!who) { toast(t("needReviewer"), true); return; }
        const m = lessons[Number(btn.dataset.revokeMemory)];
        const reason = (window.prompt(t("memoryRevokeAsk")) || "").trim();
        if (!reason) return;
        try {
          await request(`/api/runs/${encodeURIComponent(m.provenance.run_id)}/memory/${encodeURIComponent(m.mem_id)}/revoke`, {
            method: "POST",
            json: { reason, reviewer: who }
          });
          toast(t("memoryRevoked"));
          render(ui.app, d.run_id);
        } catch (e) {
          toast(e.message, true);
        }
      }));
    }

    syncRoleControls();
  }

  function renderFindingsList(d, findings, open, docWithIssue) {
    const { esc } = window.NC_API;
    const t = window.NC_I18N.t;
    const container = document.getElementById("findingsListWrap");
    if (!container) return;

    const appr = d.approval || {};
    const visible = ui.showAll ? findings : open;
    const showAck = Boolean(appr.can_review && (appr.requires_ack || []).length);

    if (!visible.length) {
      container.innerHTML = `<div class="state-panel"><p class="muted">${esc(t("noOpenFindings"))}</p></div>`;
      return;
    }

    const sevLabel = (sev) => {
      const map = { critical: t("sevCritical"), major: t("sevMajor"), minor: t("sevMinor"), info: t("sevInfo") };
      return map[String(sev || "info").toLowerCase()] || String(sev || "info");
    };

    container.innerHTML = visible.map((f) => {
      const k = fKey(f);
      const isOpen = f.outcome !== "pass" && f.severity !== "info";
      const firstEv = (f.evidence || [])[0];
      const sevCls = f.severity === "critical" ? "badge-bad" : f.severity === "major" ? "badge-warn" : "badge-neutral";
      const clickableAttrs = firstEv
        ? `data-hl-key="${esc(k)}" data-hl-doc="${esc(firstEv.doc_id)}" tabindex="0"`
        : "";
      return `
        <article class="finding-item ${firstEv ? "is-clickable" : ""} ${ui.selected === k ? "is-selected" : ""}" data-fkey="${esc(k)}" ${clickableAttrs}>
          <span class="sev-dot sev-${esc(f.severity || "info")}" aria-hidden="true"></span>
          <div class="finding-body">
            <div class="finding-top">
              <div class="finding-meta">
                <span class="rule-code">${esc(f.rule_id)}</span>
                <span class="badge badge-xs ${sevCls}">${esc(sevLabel(f.severity))}</span>
                ${f.subject ? `<span class="small muted">${esc(f.subject)}</span>` : ""}
              </div>
              ${showAck && isOpen ? `<div class="finding-right">
                <label class="ack-label"><input type="checkbox" data-ack="${esc(k)}" ${ui.acked.has(k) ? "checked" : ""}><span>${esc(t("ackLabel"))}</span></label>
              </div>` : ""}
            </div>
            <p class="finding-msg">${esc(f.message)}</p>
            ${f.expected || f.actual ? `<div class="diff-row">
              ${f.expected ? `<span class="diff-exp">${esc(f.expected)}</span>` : ""}
              ${f.expected && f.actual ? '<span class="muted" aria-hidden="true">→</span>' : ""}
              ${f.actual ? `<span class="diff-act">${esc(f.actual)}</span>` : ""}
            </div>` : ""}
          </div>
        </article>`;
    }).join("");

    const activateFinding = (item) => {
      const hlKey = item.dataset.hlKey;
      const hlDoc = item.dataset.hlDoc;
      if (!hlKey || !hlDoc) return;
      ui.selected = hlKey;
      ui.docId = hlDoc;
      container.querySelectorAll(".finding-item").forEach((it) => {
        it.classList.toggle("is-selected", it.dataset.fkey === ui.selected);
      });
      renderViewer(d, docWithIssue, findings, true);
    };

    container.querySelectorAll(".finding-item.is-clickable").forEach((item) => {
      item.addEventListener("click", (e) => {
        if (e.target.closest("label,input,a,button")) return;
        activateFinding(item);
      });
      item.addEventListener("keydown", (e) => {
        if (e.target.closest("label,input,a,button")) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          activateFinding(item);
        }
      });
    });

    container.querySelectorAll("input[data-ack]").forEach((cb) => {
      cb.addEventListener("change", () => {
        if (cb.checked) ui.acked.add(cb.dataset.ack);
        else ui.acked.delete(cb.dataset.ack);
        syncRoleControls();
      });
    });
  }

  function renderActiveTab(d, h, harnessErr, findings, open, docWithIssue) {
    const { esc } = window.NC_API;
    const t = window.NC_I18N.t;
    const panel = document.getElementById("detailTabPanel");
    if (!panel) return;

    panel.classList.remove("tab-enter");
    void panel.offsetWidth;
    panel.classList.add("tab-enter");

    if (ui.activeTab === "tasks") {
      panel.innerHTML = `
        <div class="split-pane split-tasks">
          <section class="card split-col" id="nextStepsBlock"></section>
          <section class="card split-col" id="draftBlock"></section>
        </div>`;
      renderResolution(d);
      return;
    }

    if (ui.activeTab === "ailog") {
      panel.innerHTML = `
        <div class="tab-stack">
          <section class="card" id="harnessBlock"></section>
          <section class="card" id="techMetaBlock"></section>
        </div>`;
      renderHarnessAndTech(d, h, harnessErr);
      return;
    }

    const isCleanCollapsed = open.length === 0 && !ui.showAll;
    if (isCleanCollapsed) {
      const totalRules = findings.length;
      const ready = d.readiness_status === "READY"; // no open V1 finding is not a V2 verdict
      const cleanMsg = t(ready ? "cleanStripMsg" : "pendingStripMsg").replace("{n}", String(totalRules));
      const viewAllLabel = t("viewAllRules").replace("{n}", String(totalRules));
      panel.innerHTML = `
        <div class="split-pane split-findings is-clean">
          <div class="clean-strip${ready ? "" : " is-pending"}" role="status">
            <div class="clean-strip-text">
              <span class="clean-strip-icon" aria-hidden="true">${ready ? ICON.check : ICON.warn}</span>
              <span>${esc(cleanMsg)}</span>
            </div>
            ${totalRules ? `<button id="cleanExpandBtn" class="btn btn-sm clean-strip-btn" type="button">${esc(viewAllLabel)}</button>` : ""}
          </div>
          <section class="card split-preview" id="viewer"></section>
        </div>`;

      renderViewer(d, docWithIssue, findings, false);

      document.getElementById("cleanExpandBtn")?.addEventListener("click", () => {
        ui.showAll = true;
        renderActiveTab(d, h, harnessErr, findings, open, docWithIssue);
      });
      return;
    }

    const findingsHeadRight = open.length === 0
      ? `<button id="cleanCollapseBtn" class="btn btn-sm" type="button">${esc(t("collapseBtn"))}</button>`
      : `<div class="chip-group">
          <button class="chip chip-sm" type="button" data-show-all="0" aria-pressed="${!ui.showAll}">${esc(t("openTab"))} (${open.length})</button>
          <button class="chip chip-sm" type="button" data-show-all="1" aria-pressed="${ui.showAll}">${esc(t("allTab"))} (${findings.length})</button>
        </div>`;

    panel.innerHTML = `
      <div class="split-pane split-findings">
        <section class="card split-list">
          <div class="card-head">
            <div class="card-title-group">
              <h2>${esc(t("findingsTitle"))}</h2>
              ${open.length === 0 ? `<span class="badge badge-neutral">${findings.length}</span>` : ""}
            </div>
            ${findingsHeadRight}
          </div>
          <div id="findingsListWrap"></div>
        </section>
        <section class="card split-preview" id="viewer"></section>
      </div>`;

    renderFindingsList(d, findings, open, docWithIssue);
    renderViewer(d, docWithIssue, findings, false);

    document.getElementById("cleanCollapseBtn")?.addEventListener("click", () => {
      ui.showAll = false;
      renderActiveTab(d, h, harnessErr, findings, open, docWithIssue);
    });

    panel.querySelectorAll("[data-show-all]").forEach((btn) => {
      btn.addEventListener("click", () => {
        ui.showAll = btn.dataset.showAll === "1";
        panel.querySelectorAll("[data-show-all]").forEach((b) => {
          b.setAttribute("aria-pressed", String((b.dataset.showAll === "1") === ui.showAll));
        });
        renderFindingsList(d, findings, open, docWithIssue);
      });
    });
  }

  function draw(app, d, h, harnessErr = null) {
    const { esc, fmtMoney, shortHash, badgeReadiness, badgeExecution, badgeApproval, pickFiles, TENANT } = window.NC_API;
    const t = window.NC_I18N.t;
    const dec = d.decision || {};
    const findings = [...(dec.findings || [])].sort((a, b) => (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9));
    const open = findings.filter((f) => f.outcome !== "pass" && f.severity !== "info");
    const docWithIssue = new Set(open.flatMap((f) => (f.evidence || []).map((e) => e.doc_id)));
    const history = d.history || [];
    const curIdx = history.findIndex((x) => x.run_id === d.run_id);
    const versionNo = curIdx >= 0 ? history.length - curIdx : (history.length || 1);

    if (!ui.selected) {
      const first = open.find((f) => (f.evidence || []).length) || open[0] || findings.find((f) => (f.evidence || []).length);
      if (first) {
        ui.selected = fKey(first);
        if (!ui.docId && (first.evidence || []).length) {
          ui.docId = first.evidence[0].doc_id;
        }
      }
    }
    if (!ui.docId && (d.docs || []).length) {
      ui.docId = d.docs[0].doc_id;
    }

    const appr = d.approval || {};
    const activeSteps = appr.active_approval_steps || [];
    const reqTwo = Boolean(d.requires_two_level || appr.requires_two_level);
    const execStatus = String(d.execution_status || "completed").toLowerCase();
    const res = d.resolution || { tasks: [], drafts: [] };
    const openTasksCount = (res.tasks || []).filter((tk) => tk.status !== "resolved" && tk.status !== "waived").length;
    const tasksBadgeCount = openTasksCount || (res.tasks || []).length;
    const aiAlerts = Number((h && h.blocked_calls) || 0) + Number((h && h.guardrail_alerts) || 0);

    const notices = [];
    if (d.snapshot_changed || appr.snapshot_changed) {
      notices.push(`<div class="notice notice-warn" role="status">${ICON.warn}<div class="notice-body"><span class="notice-title">${esc(t("noticeSnapTitle"))}</span><span class="mono">${esc(shortHash(d.context_hash))}</span> · ${esc(t("noticeSnapDesc"))}</div></div>`);
    }
    if (d.status === "superseded") {
      const latest = (d.history || []).find((x) => x.status !== "superseded");
      notices.push(`<div class="notice notice-info" role="status">${ICON.warn}<div class="notice-body"><span class="notice-title">${esc(t("noticeSuperseded"))}</span>${latest ? ` <a href="#/run/${encodeURIComponent(latest.run_id)}">${esc(t("openLatest"))}</a>` : ""}</div></div>`);
    }
    if ((d.changed_docs || []).length && d.status !== "superseded") {
      notices.push(`<div class="notice notice-info" role="status"><div class="notice-body"><span class="notice-title">${esc(t("noticeRevised"))}</span><span class="mono">${d.changed_docs.map(esc).join(", ")}</span></div></div>`);
    }

    app.innerHTML = `
      <header class="detail-bar card">
        <div class="detail-bar-left">
          <a class="btn btn-ghost btn-sm back-btn" href="#/">${ICON.back}<span>${esc(t("backDash"))}</span></a>
          <div class="detail-identity">
            <div class="detail-title-row">
              <h1 class="detail-title"><span class="mono">${esc(d.transaction_id)}</span>${d.supplier_id ? `<span class="detail-sep">·</span><span>${esc(d.supplier_id)}</span>` : ""}</h1>
              <span class="ver-pill mono">v${versionNo}</span>
            </div>
            <div class="detail-meta-row">
              <span class="detail-amount mono">${fmtMoney(d.amount, d.currency)}</span>
              ${badgeReadiness(d.readiness_status)}
              ${badgeApproval(d.approval_status, activeSteps.length, reqTwo)}
              ${execStatus !== "completed" ? badgeExecution(execStatus, true) : ""}
            </div>
          </div>
        </div>
        <div class="detail-bar-actions">
          <a class="btn btn-sm" href="/api/runs/${encodeURIComponent(d.run_id)}/report?tenant=${encodeURIComponent(TENANT)}" target="_blank" rel="noopener">${esc(t("exportHtml"))}</a>
          ${d.status !== "superseded" && d.status !== "approved" ? `<button id="uploadRevBtn" class="btn btn-sm" type="button">${esc(t("uploadRev"))}</button>` : ""}
        </div>
      </header>

      ${notices.join("")}

      <div class="detail-workspace">
        <div class="detail-main">
          <nav class="detail-tabs" role="tablist" aria-label="Detail sections">
            <button class="detail-tab" role="tab" type="button" data-tab="findings" aria-selected="${ui.activeTab === "findings"}">
              <span>${esc(t("tabFindingsDocs"))}</span>
              ${open.length ? `<span class="tab-count ${d.readiness_status === "BLOCKED" ? "is-bad" : "is-warn"}">${open.length}</span>` : ""}
            </button>
            <button class="detail-tab" role="tab" type="button" data-tab="tasks" aria-selected="${ui.activeTab === "tasks"}">
              <span>${esc(t("tabTasksDrafts"))}</span>
              ${tasksBadgeCount ? `<span class="tab-count">${tasksBadgeCount}</span>` : ""}
            </button>
            <button class="detail-tab" role="tab" type="button" data-tab="ailog" aria-selected="${ui.activeTab === "ailog"}">
              <span>${esc(t("tabAiLog"))}</span>
              ${aiAlerts ? `<span class="tab-count is-bad">${aiAlerts}</span>` : ""}
            </button>
          </nav>

          <div id="detailTabPanel" class="detail-tab-panel" role="tabpanel"></div>
        </div>

        <aside class="detail-sidebar">
          <section class="card" id="approvalBlock"></section>
          <div class="form-stack" id="controlsSide"></div>
        </aside>
      </div>`;

    renderActiveTab(d, h, harnessErr, findings, open, docWithIssue);
    renderSidebar(d, findings);

    document.getElementById("uploadRevBtn")?.addEventListener("click", () => pickFiles(d.transaction_id));

    app.querySelectorAll(".detail-tab").forEach((tabBtn) => {
      tabBtn.addEventListener("click", () => {
        const nextTab = tabBtn.dataset.tab || "findings";
        if (nextTab === ui.activeTab) return;
        ui.activeTab = nextTab;
        app.querySelectorAll(".detail-tab").forEach((b) => {
          b.setAttribute("aria-selected", String(b.dataset.tab === ui.activeTab));
        });
        renderActiveTab(d, h, harnessErr, findings, open, docWithIssue);
      });
    });
  }

  async function render(app, runId) {
    if (ui.runId !== runId) {
      Object.assign(ui, {
        runId,
        activeTab: "findings",
        showAll: false,
        selected: null,
        docId: null,
        acked: new Set(),
        data: null,
        harness: null,
        harnessErr: null
      });
    }
    ui.app = app;
    renderLoading(app);
    try {
      const encId = encodeURIComponent(runId);
      let harnessErr = null;
      const [d, h] = await Promise.all([
        window.NC_API.request(`/api/runs/${encId}`),
        window.NC_API.request(`/api/runs/${encId}/harness`).catch((err) => {
          harnessErr = (err && err.message) || `/api/runs/${runId}/harness`;
          return null;
        })
      ]);
      ui.data = d;
      ui.harness = h;
      ui.harnessErr = harnessErr;
      draw(app, d, h, harnessErr);
      if (d.is_v2) {
        const link = document.createElement("a");
        link.href = "#/payment/" + encId;
        link.className = "btn";
        link.textContent = "Policy Gate V2";
        app.prepend(link);
      }
    } catch (e) {
      renderError(app, runId, e);
    }
  }

  window.NC_DETAIL = { render, syncRole: syncRoleControls };
})();
