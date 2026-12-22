/* TradeGuard AI UI V2 — Dashboard view (#/). */
(() => {
  "use strict";

  const ICON = {
    demo: '<svg class="icon" viewBox="0 0 24 24" stroke-width="2" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
    upload: '<svg class="icon" viewBox="0 0 24 24" stroke-width="2" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>',
    file: '<svg class="icon" viewBox="0 0 24 24" stroke-width="2" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="12" y1="18" x2="12" y2="12"/><polyline points="9 15 12 12 15 15"/></svg>',
    chevron: '<svg class="icon row-chevron" viewBox="0 0 24 24" stroke-width="2" aria-hidden="true"><polyline points="9 18 15 12 9 6"/></svg>',
    grid: '<svg class="icon" viewBox="0 0 24 24" stroke-width="2" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>',
    list: '<svg class="icon" viewBox="0 0 24 24" stroke-width="2" aria-hidden="true"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>',
    folder: '<svg class="icon" viewBox="0 0 24 24" stroke-width="2" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>',
    plus: '<svg class="icon" viewBox="0 0 24 24" stroke-width="2" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>'
  };

  const VIEW_KEY = "nc.view";
  let activeFilter = "all";
  let activeView = "grid";
  let cachedTxs = [];

  function readSavedView() {
    const saved = window.NC_API && window.NC_API.store ? window.NC_API.store.get(VIEW_KEY) : null;
    return saved === "list" || saved === "grid" ? saved : "grid";
  }

  function saveView(mode) {
    activeView = mode === "list" ? "list" : "grid";
    if (window.NC_API && window.NC_API.store) {
      window.NC_API.store.set(VIEW_KEY, activeView);
    }
  }

  function readinessOf(tx) {
    if (tx.readiness_status) return String(tx.readiness_status).toUpperCase();
    const d = String(tx.decision || "").toLowerCase();
    if (d === "ready_for_approval") return "READY";
    if (d === "needs_review") return "NEEDS_REVIEW";
    if (d === "blocked") return "BLOCKED";
    return "NOT_ASSESSED";
  }

  function executionOf(tx) {
    return String(tx.execution_status || "completed").toLowerCase();
  }

  function approvalOf(tx) {
    return tx.approval_status || tx.status || "pending";
  }

  function matchesFilter(tx, mode) {
    if (mode === "all") return true;
    if (mode === "step2") {
      return approvalOf(tx) === "pending_second_approval" || Boolean(tx.requires_two_level);
    }
    return readinessOf(tx) === mode;
  }

  function renderLoading(app) {
    const t = window.NC_I18N.t;
    app.innerHTML = `
      <div class="page-head"><h1>${window.NC_API.esc(t("dashTitle"))}</h1></div>
      <section class="card">
        <div class="skeleton-list" aria-busy="true" aria-label="${window.NC_API.esc(t("loadingLabel"))}">
          <div class="skeleton-row"></div>
          <div class="skeleton-row"></div>
          <div class="skeleton-row"></div>
        </div>
      </section>`;
  }

  function renderError(app, err) {
    const { esc } = window.NC_API;
    const t = window.NC_I18N.t;
    app.innerHTML = `
      <div class="page-head"><h1>${esc(t("dashTitle"))}</h1></div>
      <section class="card state-panel">
        <div class="notice notice-bad" role="status">
          <div class="notice-body">
            <span class="notice-title">${esc(t("errorTitle"))}</span>
            <span class="mono">${esc(err && err.message ? err.message : "/api/transactions")}</span>
          </div>
          <button id="retryDashBtn" class="btn btn-sm" type="button">${esc(t("retryBtn"))}</button>
        </div>
      </section>`;
    const btn = document.getElementById("retryDashBtn");
    if (btn) btn.addEventListener("click", () => render(app));
  }

  function renderGrid(filtered) {
    const { esc, fmtMoney, badgeReadiness, badgeExecution, badgeApproval } = window.NC_API;
    const t = window.NC_I18N.t;

    const cardsHtml = filtered.map((tx) => {
      const r = readinessOf(tx);
      const ex = executionOf(tx);
      const ap = approvalOf(tx);
      const subParts = [tx.invoice_number, tx.runs > 1 ? `v${tx.runs}` : "v1"].filter(Boolean).map(esc);
      const amtSub = tx.requires_two_level ? t("twoLevelShort") : t("oneLevelShort");
      const execPill = ex !== "completed" ? badgeExecution(ex, true) : "";
      const href = `#/run/${encodeURIComponent(tx.run_id)}`;
      return `
        <a class="tx-folder" href="${href}" data-run="${esc(tx.run_id)}" data-readiness="${esc(r)}" data-execution="${esc(ex)}" data-approval="${esc(ap)}">
          <div class="tx-folder-head">
            <div class="tx-folder-id-group">
              <span class="tx-folder-icon" aria-hidden="true">${ICON.folder}</span>
              <span class="tx-folder-id mono">${esc(tx.transaction_id)}</span>
            </div>
            <div class="tx-folder-badges">${badgeReadiness(r)}${execPill}</div>
          </div>
          <div class="tx-folder-body">
            <div class="tx-folder-supplier">${tx.supplier_id ? esc(tx.supplier_id) : '<span class="muted">—</span>'}</div>
            ${subParts.length ? `<div class="tx-folder-meta mono">${subParts.join(" · ")}</div>` : ""}
            <div class="tx-folder-amount mono">${fmtMoney(tx.amount, tx.currency)}</div>
          </div>
          <div class="tx-folder-foot">
            <span class="tx-folder-tier">${esc(amtSub)}</span>
            <div class="tx-folder-foot-right">
              ${badgeApproval(ap, ap === "pending_second_approval" ? 1 : 0, Boolean(tx.requires_two_level))}
              ${tx.is_v2 ? `<span class="btn btn-xs tx-v2-btn" role="button" tabindex="0" data-v2-run="${esc(tx.run_id)}">${esc(t("openV2Btn"))}</span>` : ""}
            </div>
          </div>
        </a>`;
    }).join("");

    return `<div class="tx-grid" id="txGrid">${cardsHtml}</div>`;
  }

  function renderTable(filtered) {
    const { esc, fmtMoney, badgeReadiness, badgeExecution, badgeApproval } = window.NC_API;
    const t = window.NC_I18N.t;

    const rowsHtml = filtered.map((tx) => {
      const r = readinessOf(tx);
      const ex = executionOf(tx);
      const ap = approvalOf(tx);
      const subParts = [tx.invoice_number, tx.runs > 1 ? `v${tx.runs}` : "v1"].filter(Boolean).map(esc);
      const amtSub = tx.requires_two_level ? t("twoLevelShort") : t("oneLevelShort");
      const execPill = ex !== "completed" ? badgeExecution(ex, true) : "";
      const href = `#/run/${encodeURIComponent(tx.run_id)}`;
      return `
        <tr data-run="${esc(tx.run_id)}" data-readiness="${esc(r)}" data-execution="${esc(ex)}" data-approval="${esc(ap)}">
          <td data-label="${esc(t("colTx"))}">
            <a class="tx-link" href="${href}">
              <span class="tx-primary mono">${esc(tx.transaction_id)}</span>
              ${subParts.length ? `<span class="tx-sub">${subParts.join(" · ")}</span>` : ""}
            </a>
          </td>
          <td data-label="${esc(t("colSupplier"))}">
            <div class="tx-supplier">${tx.supplier_id ? esc(tx.supplier_id) : '<span class="muted">—</span>'}</div>
          </td>
          <td class="num" data-label="${esc(t("colAmount"))}">
            <div class="tx-primary mono">${fmtMoney(tx.amount, tx.currency)}</div>
            <div class="tx-sub">${esc(amtSub)}</div>
          </td>
          <td data-label="${esc(t("colReadiness"))}">
            <div class="badge-stack">${badgeReadiness(r)}${execPill}</div>
          </td>
          <td data-label="${esc(t("colApproval"))}">
            <div class="approval-cell">
              ${badgeApproval(ap, ap === "pending_second_approval" ? 1 : 0, Boolean(tx.requires_two_level))}
              ${tx.is_v2 ? `<a class="btn btn-xs tx-v2-btn" href="#/payment/${encodeURIComponent(tx.run_id)}">${esc(t("openV2Btn"))}</a>` : ""}
              ${ICON.chevron}
            </div>
          </td>
        </tr>`;
    }).join("");

    return `
      <table class="tx-table tx">
        <thead>
          <tr>
            <th>${esc(t("colTx"))}</th>
            <th>${esc(t("colSupplier"))}</th>
            <th class="num">${esc(t("colAmount"))}</th>
            <th>${esc(t("colReadiness"))}</th>
            <th>${esc(t("colApproval"))}</th>
          </tr>
        </thead>
        <tbody id="txBody">${rowsHtml}</tbody>
      </table>`;
  }

  function renderRows(txs) {
    const { esc } = window.NC_API;
    const t = window.NC_I18N.t;
    const filtered = txs.filter((tx) => matchesFilter(tx, activeFilter));

    if (!filtered.length) {
      return `
        <div class="state-panel">
          <h3>${esc(txs.length ? t("emptyFilterTitle") : t("emptyTitle"))}</h3>
          ${txs.length ? "" : `<button id="seedEmptyBtn" class="btn btn-primary" type="button">${esc(t("load3Demo"))}</button>`}
        </div>`;
    }

    return activeView === "list" ? renderTable(filtered) : renderGrid(filtered);
  }

  function draw(app, txs) {
    const { esc, pickFiles, uploadFiles, request, toast } = window.NC_API;
    const t = window.NC_I18N.t;
    const countR = (code) => txs.filter((tx) => readinessOf(tx) === code).length;
    const countStep2 = txs.filter((tx) => matchesFilter(tx, "step2")).length;

    app.innerHTML = `
      <div class="page-head">
        <h1>${esc(t("dashTitle"))}</h1>
        <div class="page-actions">
          <a id="newPaymentV2Btn" class="btn btn-primary" href="#/payment">${ICON.plus}<span>${esc(t("newPaymentV2Btn"))}</span></a>
          <button id="uploadBtn" class="btn" type="button">${ICON.upload}<span>${esc(t("uploadBtn"))}</span></button>
          <button id="seedBtn" class="btn btn-ghost" type="button">${ICON.demo}<span>${esc(t("loadDemoBtn"))}</span></button>
        </div>
      </div>

      <section class="stats-grid" aria-label="${esc(t("colReadiness"))}">
        <button class="stat-card" type="button" data-filter="all" aria-pressed="${activeFilter === "all"}">
          <span class="stat-label">${esc(t("kpiTotal"))}</span>
          <span class="stat-value">${txs.length}</span>
        </button>
        <button class="stat-card stat-ok" type="button" data-filter="READY" aria-pressed="${activeFilter === "READY"}">
          <span class="stat-label">${esc(t("kpiReady"))}</span>
          <span class="stat-value">${countR("READY")}</span>
        </button>
        <button class="stat-card stat-warn" type="button" data-filter="NEEDS_REVIEW" aria-pressed="${activeFilter === "NEEDS_REVIEW"}">
          <span class="stat-label">${esc(t("kpiReview"))}</span>
          <span class="stat-value">${countR("NEEDS_REVIEW")}</span>
        </button>
        <button class="stat-card stat-bad" type="button" data-filter="BLOCKED" aria-pressed="${activeFilter === "BLOCKED"}">
          <span class="stat-label">${esc(t("kpiBlocked"))}</span>
          <span class="stat-value">${countR("BLOCKED")}</span>
        </button>
      </section>

      <section id="dropzone" class="dropzone" aria-label="${esc(t("uploadBtn"))}">
        <div class="dropzone-info">
          <span class="dropzone-icon" aria-hidden="true">${ICON.file}</span>
          <div class="dropzone-text">
            <span class="dropzone-title">${esc(t("dropTitle"))}</span>
            <span class="dropzone-hint">${esc(t("dropHint"))}</span>
          </div>
        </div>
        <div class="dropzone-actions">
          <button id="chooseFilesBtn" class="btn btn-sm" type="button">${esc(t("chooseFiles"))}</button>
          <button id="seedDropBtn" class="btn btn-sm btn-ghost" type="button">${esc(t("load3Demo"))}</button>
        </div>
      </section>

      <section class="card" aria-label="${esc(t("colTx"))}">
        <div class="filter-bar">
          <div class="chip-group" role="group" aria-label="${esc(t("colReadiness"))}">
            <button class="chip" type="button" data-filter="all" aria-pressed="${activeFilter === "all"}">${esc(t("filterAll"))} (${txs.length})</button>
            <button class="chip" type="button" data-filter="READY" aria-pressed="${activeFilter === "READY"}">${esc(t("filterReady"))} (${countR("READY")})</button>
            <button class="chip" type="button" data-filter="NEEDS_REVIEW" aria-pressed="${activeFilter === "NEEDS_REVIEW"}">${esc(t("filterReview"))} (${countR("NEEDS_REVIEW")})</button>
            <button class="chip" type="button" data-filter="BLOCKED" aria-pressed="${activeFilter === "BLOCKED"}">${esc(t("filterBlocked"))} (${countR("BLOCKED")})</button>
            <button class="chip" type="button" data-filter="step2" aria-pressed="${activeFilter === "step2"}">${esc(t("filterStep2"))} (${countStep2})</button>
          </div>
          <div class="view-switch" role="group" aria-label="${esc(t("viewModeLabel"))}">
            <button class="view-switch-btn" type="button" data-view="grid" aria-pressed="${activeView === "grid"}">${ICON.grid}<span>${esc(t("viewGrid"))}</span></button>
            <button class="view-switch-btn" type="button" data-view="list" aria-pressed="${activeView === "list"}">${ICON.list}<span>${esc(t("viewList"))}</span></button>
          </div>
        </div>
        <div id="txTableWrap">${renderRows(txs)}</div>
      </section>`;

    const doSeed = async () => {
      try {
        await request("/api/demo/seed", { method: "POST" });
        toast(t("demoLoaded"));
        render(app);
      } catch (e) {
        toast(e.message, true);
      }
    };

    const bindTableEvents = () => {
      app.querySelectorAll("tr[data-run]").forEach((tr) => {
        tr.addEventListener("click", (e) => {
          if (e.target.closest("a,button")) return;
          location.hash = `#/run/${encodeURIComponent(tr.dataset.run)}`;
        });
      });
      app.querySelectorAll("[data-v2-run]").forEach((btn) => {
        const goV2 = (e) => {
          e.preventDefault();
          e.stopPropagation();
          const rid = btn.dataset.v2Run;
          if (rid) location.hash = `#/payment/${encodeURIComponent(rid)}`;
        };
        btn.addEventListener("click", goV2);
        btn.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") goV2(e);
        });
      });
      const se = document.getElementById("seedEmptyBtn");
      if (se) se.addEventListener("click", doSeed);
    };

    document.getElementById("seedBtn")?.addEventListener("click", doSeed);
    document.getElementById("seedDropBtn")?.addEventListener("click", doSeed);
    document.getElementById("uploadBtn")?.addEventListener("click", () => pickFiles(null));
    document.getElementById("chooseFilesBtn")?.addEventListener("click", () => pickFiles(null));

    const updateListWrap = (animate = false) => {
      const wrap = document.getElementById("txTableWrap");
      if (!wrap) return;
      wrap.innerHTML = renderRows(cachedTxs);
      if (animate) {
        wrap.classList.remove("view-enter");
        void wrap.offsetWidth;
        wrap.classList.add("view-enter");
      }
      bindTableEvents();
    };

    app.querySelectorAll("[data-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeFilter = btn.dataset.filter || "all";
        app.querySelectorAll("[data-filter]").forEach((b) => {
          b.setAttribute("aria-pressed", String(b.dataset.filter === activeFilter));
        });
        updateListWrap(false);
      });
    });

    app.querySelectorAll("[data-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextView = btn.dataset.view === "list" ? "list" : "grid";
        if (nextView === activeView) return;
        saveView(nextView);
        app.querySelectorAll("[data-view]").forEach((b) => {
          b.setAttribute("aria-pressed", String(b.dataset.view === activeView));
        });
        updateListWrap(true);
      });
    });

    const dz = document.getElementById("dropzone");
    if (dz) {
      dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("is-over"); });
      dz.addEventListener("dragleave", () => dz.classList.remove("is-over"));
      dz.addEventListener("drop", (e) => {
        e.preventDefault();
        dz.classList.remove("is-over");
        if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
          uploadFiles([...e.dataTransfer.files], null);
        }
      });
    }

    bindTableEvents();
  }

  async function render(app) {
    activeView = readSavedView();
    renderLoading(app);
    try {
      cachedTxs = await window.NC_API.request("/api/transactions");
      draw(app, cachedTxs);
    } catch (e) {
      renderError(app, e);
    }
  }

  window.NC_DASHBOARD = { render };
})();
