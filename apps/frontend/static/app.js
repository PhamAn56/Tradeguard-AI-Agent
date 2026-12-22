/* TradeGuard AI UI V2 — App bootstrap, topbar controls, and hash router. */
(() => {
  "use strict";

  const ROLE_ORDER = ["ap", "finance_manager", "cfo", "controller"];
  const THEME_KEY = "nc.theme";
  const $app = document.getElementById("app");
  const $role = document.getElementById("roleSelect");
  const $reviewer = document.getElementById("reviewerInput");
  const $lang = document.getElementById("langToggle");
  const $theme = document.getElementById("themeToggle");
  const $mode = document.getElementById("authModePill");

  function readSavedTheme() {
    try {
      const saved = localStorage.getItem(THEME_KEY);
      if (saved === "dark" || saved === "light") return saved;
    } catch {
      /* ignore storage errors */
    }
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light";
  }

  function applyTheme(theme) {
    const isDark = theme === "dark";
    if (isDark) {
      document.documentElement.setAttribute("data-theme", "dark");
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
    if ($theme) {
      $theme.setAttribute("aria-pressed", String(isDark));
      $theme.setAttribute("aria-label", window.NC_I18N.t("themeToggleLabel"));
      $theme.setAttribute("title", window.NC_I18N.t(isDark ? "themeLight" : "themeDark"));
    }
  }

  function formatRoleOption(key, cfg) {
    const { fmtUsdShort } = window.NC_API;
    const shortMap = { ap: "AP", finance_manager: "FM", cfo: "CFO", controller: "Controller" };
    const base = shortMap[key] || key;
    if (cfg && cfg.can_approve && Number(cfg.max_single_approval_usd) > 0) {
      return `${base} (≤ ${fmtUsdShort(cfg.max_single_approval_usd)})`;
    }
    return base;
  }

  function populateRoles(uiCfg) {
    if (!$role || !uiCfg || !uiCfg.roles) return;
    const keys = ROLE_ORDER.filter((k) => uiCfg.roles[k]);
    Object.keys(uiCfg.roles).forEach((k) => {
      if (!keys.includes(k)) keys.push(k);
    });
    $role.textContent = "";
    keys.forEach((k) => {
      const opt = document.createElement("option");
      opt.value = k;
      opt.textContent = formatRoleOption(k, uiCfg.roles[k]);
      $role.appendChild(opt);
    });
    if (keys.includes(window.NC_API.state.role)) {
      $role.value = window.NC_API.state.role;
    } else if (keys.length) {
      window.NC_API.state.role = keys[0];
      $role.value = keys[0];
    }
  }

  function applyAuthMode(uiCfg) {
    if (!$mode || !uiCfg) return;
    const isStrict = String(uiCfg.auth_mode || "demo").toLowerCase() === "strict";
    $mode.setAttribute("data-i18n", isStrict ? "modeStrict" : "modeDemo");
    $mode.textContent = window.NC_I18N.t(isStrict ? "modeStrict" : "modeDemo");
    $mode.classList.toggle("is-strict", isStrict);
  }

  async function loadConfig() {
    try {
      const cfg = await window.NC_API.request("/api/config/ui");
      window.NC_API.state.config = cfg;
      populateRoles(cfg);
      applyAuthMode(cfg);
    } catch {
      /* fallback to default role options already in HTML */
    }
  }

  function route() {
    if (!$app) return;
    if (location.hash.startsWith("#/payment")) {
      const rawId = location.hash.split("/")[2] || "";
      let payRunId = rawId;
      try { payRunId = decodeURIComponent(rawId); } catch { /* keep raw */ }
      window.renderPayment($app, payRunId || undefined);
      return;
    }
    const m = location.hash.match(/^#\/run\/([^/?#]+)/);
    if (m) {
      let runId = m[1];
      try { runId = decodeURIComponent(m[1]); } catch { /* keep raw */ }
      window.NC_DETAIL.render($app, runId);
    } else {
      window.NC_DASHBOARD.render($app);
    }
    window.scrollTo(0, 0);
  }

  function init() {
    const { state, store, initFilePicker } = window.NC_API;
    initFilePicker();
    applyTheme(readSavedTheme());
    window.NC_I18N.applyStatic();

    if ($theme) {
      $theme.addEventListener("click", () => {
        const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
        store.set(THEME_KEY, next);
        applyTheme(next);
      });
    }

    if ($role) {
      $role.value = state.role;
      $role.addEventListener("change", () => {
        state.role = $role.value;
        store.set("nc.role", state.role);
        if (location.hash.startsWith("#/run/")) {
          window.NC_DETAIL.syncRole();
        } else {
          route();
        }
      });
    }

    if ($reviewer) {
      $reviewer.value = state.reviewer;
      $reviewer.addEventListener("input", () => {
        state.reviewer = $reviewer.value.trim();
        store.set("nc.reviewer", state.reviewer);
        if (location.hash.startsWith("#/run/")) {
          window.NC_DETAIL.syncRole();
        }
      });
    }

    if ($lang) {
      $lang.addEventListener("click", () => {
        const next = window.NC_I18N.getLang() === "vi" ? "en" : "vi";
        window.NC_I18N.setLang(next);
        route();
      });
    }

    window.addEventListener("hashchange", route);
    loadConfig().finally(route);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
