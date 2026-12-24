/* TradeGuard AI UI V2 — API client, XSS escaping, formatting, and upload helpers. */
(() => {
  "use strict";

  const TENANT = "t-harbourline";
  const ESC_MAP = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

  function esc(v) {
    return String(v ?? "").replace(/[&<>"']/g, (c) => ESC_MAP[c]);
  }

  const store = {
    get(k) {
      try { return localStorage.getItem(k); } catch { return null; }
    },
    set(k, v) {
      try { localStorage.setItem(k, v); } catch { /* unavailable */ }
    }
  };

  const state = {
    role: store.get("nc.role") || "finance_manager",
    reviewer: store.get("nc.reviewer") ?? "Minh Nguyen",
    config: null
  };

  let toastTimer = null;
  function toast(msg, bad = false) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = String(msg ?? "");
    el.className = bad ? "toast is-bad" : "toast";
    el.hidden = false;
    void el.offsetWidth;
    el.classList.add("is-visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.classList.remove("is-visible");
      toastTimer = setTimeout(() => { el.hidden = true; }, 200);
    }, bad ? 4800 : 2500);
  }

  function buildHeaders(extra = {}) {
    return {
      "X-Tenant-Id": TENANT,
      "X-Principal-Type": "human",
      "X-Role": state.role || "finance_manager",
      ...extra
    };
  }

  async function request(path, opts = {}) {
    const { json, headers: extraHeaders, ...rest } = opts;
    const headers = buildHeaders(extraHeaders);
    const fetchOpts = { ...rest, headers };
    if (json !== undefined) {
      headers["Content-Type"] = "application/json";
      fetchOpts.body = JSON.stringify(json);
    }
    const res = await fetch(path, fetchOpts);
    let data = null;
    try { data = await res.json(); } catch { /* non-JSON */ }
    if (!res.ok) {
      const d = data && data.detail;
      const msg = typeof d === "string"
        ? d
        : d && d.message
          ? `${d.message}: ${(d.errors || []).map((e) => String(e.error || "").split("\n")[0]).join("; ")}`
          : `HTTP ${res.status}`;
      const err = new Error(msg);
      err.status = res.status;
      err.code = data && data.code;
      err.data = data;
      throw err;
    }
    return data;
  }

  function fmtMoney(v, cur) {
    if (v === null || v === undefined || v === "") return "—";
    const n = Number(v);
    if (Number.isNaN(n)) return esc(v);
    const num = n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return cur ? `${esc(cur)} ${num}` : num;
  }

  function fmtUsdShort(n) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return "";
    const v = Number(n);
    if (v >= 1000 && v % 1000 === 0) return `$${v / 1000}k`;
    return `$${v.toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
  }

  function fmtTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return esc(iso);
    const locale = window.NC_I18N && window.NC_I18N.getLang() === "en" ? "en-GB" : "vi-VN";
    return d.toLocaleString(locale, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }

  function fmtClock(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return esc(iso);
    return d.toLocaleTimeString("en-GB", { hour12: false });
  }

  function fmtVal(v) {
    if (v === null || v === undefined || v === "") return '<span class="muted">—</span>';
    if (typeof v === "boolean") {
      const t = window.NC_I18N ? window.NC_I18N.t : (k) => (k === "yesLabel" ? "Yes" : "No");
      return esc(v ? t("yesLabel") : t("noLabel"));
    }
    return esc(v);
  }

  function prettyKey(k) {
    return String(k || "")
      .replace(/_kg$/, " (kg)")
      .replace(/_/g, " ")
      .replace(/\bpo\b/i, "PO")
      .replace(/\bbl\b/i, "B/L")
      .replace(/^\w/, (c) => c.toUpperCase());
  }

  function shortHash(h) {
    const s = String(h || "");
    if (s.length <= 16) return s || "—";
    return `${s.slice(0, 12)}…${s.slice(-4)}`;
  }

  function badgeReadiness(status) {
    const t = window.NC_I18N ? window.NC_I18N.t : (k) => k;
    const s = String(status || "NOT_ASSESSED").toUpperCase();
    const map = {
      READY: ["badge-ok", t("readinessReady")],
      NEEDS_REVIEW: ["badge-warn", t("readinessReview")],
      BLOCKED: ["badge-bad", t("readinessBlocked")],
      NOT_ASSESSED: ["badge-neutral", t("readinessNotAssessed")]
    };
    const [cls, label] = map[s] || ["badge-neutral", s];
    return `<span class="badge badge-dot ${cls}" data-status="${esc(s)}">${esc(label)}</span>`;
  }

  function badgeExecution(status, compact = false) {
    const t = window.NC_I18N ? window.NC_I18N.t : (k) => k;
    const s = String(status || "completed").toLowerCase();
    const map = {
      completed: ["badge-neutral", t("execCompleted")],
      running: ["badge-brand", t("execRunning")],
      failed: ["badge-bad", t("execFailed")],
      rejected: ["badge-bad", t("execRejected")],
      superseded: ["badge-neutral", t("execSuperseded")]
    };
    const [cls, label] = map[s] || ["badge-neutral", s];
    return `<span class="badge ${compact ? "badge-xs" : ""} ${cls}" data-exec="${esc(s)}">${esc(label)}</span>`;
  }

  function badgeApproval(status, activeSteps = 0, requiresTwoLevel = false) {
    const t = window.NC_I18N ? window.NC_I18N.t : (k) => k;
    const s = String(status || "pending").toLowerCase();
    if (s === "approved") {
      const suffix = requiresTwoLevel ? " (2/2)" : "";
      return `<span class="badge badge-ok" data-approval="${esc(s)}">${esc(t("statusApproved") + suffix)}</span>`;
    }
    if (s === "pending_second_approval") {
      return `<span class="badge badge-brand" data-approval="${esc(s)}">${esc(t("statusStep2"))}</span>`;
    }
    if (s === "invalidated_snapshot_changed" || s === "invalidated") {
      return `<span class="badge badge-warn" data-approval="${esc(s)}">${esc(t("statusInvalidated"))}</span>`;
    }
    if (s === "rejected") {
      return `<span class="badge badge-bad" data-approval="${esc(s)}">${esc(t("statusRejected"))}</span>`;
    }
    if (s === "fix_requested") {
      return `<span class="badge badge-warn" data-approval="${esc(s)}">${esc(t("statusFix"))}</span>`;
    }
    if (s === "superseded") {
      return `<span class="badge badge-neutral" data-approval="${esc(s)}">${esc(t("statusSuperseded"))}</span>`;
    }
    if (s === "not_required") {
      return `<span class="badge badge-neutral" data-approval="${esc(s)}">${esc(t("statusNotRequired"))}</span>`;
    }
    const suffix = requiresTwoLevel && activeSteps > 0 ? ` (${activeSteps}/2)` : "";
    return `<span class="badge badge-neutral" data-approval="${esc(s)}">${esc(t("statusPending") + suffix)}</span>`;
  }

  /* REL-H6: who actually investigated. Anything not proven live is never labelled "Live V2". */
  function badgeAgentMode(agent) {
    const { provider_mode: mode, actual_variant: variant, stop_reason: stop } = agent || {};
    const [key, cls] = !mode && !variant
      ? ["modeNone", "badge-neutral"]
      : mode === "live" && variant === "v2"
        ? (stop === "SYSTEM_FAILURE" ? ["modeLiveFailed", "badge-bad"] : ["modeLive", "badge-ok"])
        : mode === "injected"
          ? ["modeMock", "badge-warn"]
          : mode === "deterministic"
            ? ["modeRule", "badge-neutral"]
            : ["modeFallback", "badge-warn"];
    return `<span class="badge ${cls}" data-agent-mode="${key}">${esc(window.NC_I18N.t(key))}</span>`;
  }

  let pendingRevision = null;
  function pickFiles(revisionOf = null) {
    const pick = document.getElementById("filepick");
    if (!pick) return;
    pendingRevision = revisionOf;
    pick.value = "";
    pick.click();
  }

  async function uploadFiles(files, revisionOf = null) {
    const t = window.NC_I18N.t;
    if (!files || !files.length) return;
    if (files.length === 1 && /\.json$/i.test(files[0].name)) {
      const fd = new FormData();
      fd.append("file", files[0]);
      const q = revisionOf ? `?revision_of=${encodeURIComponent(revisionOf)}` : "";
      toast(t("checkingFile"));
      try {
        const r = await request(`/api/runs${q}`, { method: "POST", body: fd });
        toast(r.deduplicated ? t("uploadDedup") : t("uploadDone"));
        location.hash = `#/run/${encodeURIComponent(r.run_id)}`;
      } catch (e) {
        toast(e.message, true);
      }
      return;
    }

    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    if (revisionOf) fd.append("revision_of", revisionOf);
    toast(t("checkingFile"));
    try {
      const job = await request("/api/batches", { method: "POST", body: fd });
      toast(job.deduplicated ? t("uploadDedup") : t("uploadDone"));
      location.hash = `#/run/${encodeURIComponent(job.run_id)}`;
    } catch (e) {
      toast(e.message, true);
    }
  }

  function initFilePicker() {
    const pick = document.getElementById("filepick");
    if (!pick || pick._bound) return;
    pick._bound = true;
    pick.addEventListener("change", () => {
      if (pick.files && pick.files.length) {
        uploadFiles([...pick.files], pendingRevision);
      }
    });
  }

  window.NC_API = {
    TENANT,
    esc,
    store,
    state,
    toast,
    request,
    fmtMoney,
    fmtUsdShort,
    fmtTime,
    fmtClock,
    fmtVal,
    prettyKey,
    shortHash,
    badgeReadiness,
    badgeExecution,
    badgeApproval,
    badgeAgentMode,
    pickFiles,
    uploadFiles,
    initFilePicker
  };
})();
